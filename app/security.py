from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from secrets import compare_digest, token_urlsafe

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .db import Problem, now, write
from .models import Event, Invitation, LoginAttempt, LoginSession, User
from .schemas import Credentials, InviteInput, Registration

COOKIE = "workhub_session"
SESSION_TTL = timedelta(hours=12)
PASSWORDS = PasswordHasher()
DUMMY_HASH = PASSWORDS.hash(token_urlsafe())


@dataclass(frozen=True)
class Identity:
    id: int
    name: str
    role: str
    csrf: str
    token_hash: str

    def admin(self) -> None:
        if self.role != "admin":
            raise Problem(403, "Требуются права администратора")

    def executor(self) -> None:
        if self.role != "executor":
            raise Problem(403, "Действие доступно исполнителю")


def digest(raw: str) -> str:
    return sha256(raw.encode()).hexdigest()


def identity(request: Request) -> Identity:
    token = request.cookies.get(COOKIE, "")
    if not 32 <= len(token) <= 64:
        raise Problem(401, "Войдите в систему")
    with request.app.state.db() as db:
        row = db.execute(
            select(LoginSession, User)
            .join(User)
            .where(LoginSession.token_hash == digest(token), LoginSession.expires > now(), User.active.is_(True))
        ).one_or_none()
        if row is None:
            raise Problem(401, "Сессия завершена")
        session, user = row
        return Identity(user.id, user.name, user.role, session.csrf, session.token_hash)


def mutation(request: Request, actor: Identity = Depends(identity)) -> Identity:
    token = request.headers.get("x-csrf-token", "")
    if not compare_digest(token.encode(), actor.csrf.encode()):
        raise Problem(403, "Обновите страницу и повторите действие")
    return actor


def admin_read(actor: Identity = Depends(identity)) -> Identity:
    actor.admin()
    return actor


def admin_write(actor: Identity = Depends(mutation)) -> Identity:
    actor.admin()
    return actor


def client_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
        raise Problem(403, "Запрос с другого сайта")


def authenticate(db: Session, data: Credentials, ip: str, previous: str) -> str:
    timestamp = now()
    key = digest(f"login:{ip}:{data.login}")
    with write(db):
        db.execute(delete(LoginAttempt).where(LoginAttempt.deadline <= timestamp))
        for scope, limit in ((digest(f"ip:{ip}"), 30), (key, 5)):
            attempt = db.get(LoginAttempt, scope)
            if attempt and attempt.count >= limit:
                raise Problem(429, "Слишком много попыток. Повторите через 10 минут")
            if attempt:
                attempt.count += 1
            else:
                db.add(LoginAttempt(key=scope, count=1, deadline=timestamp + timedelta(minutes=10)))
        user = db.scalar(select(User).where(User.login == data.login, User.active.is_(True)))
    password_hash = user.password_hash if user else DUMMY_HASH
    try:
        PASSWORDS.verify(password_hash, data.password)
    except VerifyMismatchError:
        raise Problem(401, "Неверный логин или пароль") from None
    if user is None:
        raise Problem(401, "Неверный логин или пароль")
    raw = token_urlsafe(32)
    user_id = user.id
    with write(db):
        db.refresh(user)
        if not user.active or user.password_hash != password_hash:
            raise Problem(401, "Неверный логин или пароль")
        db.execute(delete(LoginAttempt).where(LoginAttempt.key == key))
        db.execute(delete(LoginSession).where(
            (LoginSession.expires <= timestamp) | (LoginSession.token_hash == digest(previous))
        ))
        db.add(LoginSession(token_hash=digest(raw), user_id=user_id, csrf=token_urlsafe(32),
                            expires=timestamp + SESSION_TTL))
    return raw


def invite(db: Session, actor: Identity, data: InviteInput) -> dict:
    actor.admin()
    token = token_urlsafe(32)
    expires = now() + timedelta(hours=data.hours)
    with write(db):
        db.add(Invitation(token_hash=digest(token), issuer_id=actor.id, name=data.name,
                          role=data.role, expires=expires))
        db.add(Event(actor_id=actor.id, action="invitation_created", detail=data.name))
    return {"token": token, "expires": expires.isoformat() + "Z"}


def register(db: Session, data: Registration) -> None:
    key = digest(data.token)
    with db.begin():
        invitation = db.get(Invitation, key)
        if not invitation or invitation.used_at or invitation.expires <= now():
            raise Problem(410, "Приглашение недействительно или истекло")
    password_hash = PASSWORDS.hash(data.password)
    with write(db):
        db.refresh(invitation)
        timestamp = now()
        if invitation.used_at or invitation.expires <= timestamp:
            raise Problem(410, "Приглашение недействительно или истекло")
        if db.scalar(select(User.id).where(User.login == data.login)):
            raise Problem(409, "Логин уже используется")
        invitation.used_at = timestamp
        db.add(User(login=data.login, name=invitation.name, role=invitation.role,
                    password_hash=password_hash))
        db.add(Event(actor_id=invitation.issuer_id, action="invitation_used", detail=data.login))

