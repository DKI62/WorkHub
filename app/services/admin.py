from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from ..db import Problem, write
from ..models import Direction, LoginSession, Order, State, User
from ..schemas import DirectionInput, TeamChange
from ..security import Identity
from .orders import event


def list_directions(db: Session, actor: Identity) -> list[dict]:
    query = select(Direction).order_by(Direction.name)
    if actor.role != "admin":
        query = query.where(Direction.active.is_(True))
    return [{"id": row.id, "name": row.name, "active": row.active} for row in db.scalars(query)]


def save_direction(db: Session, actor: Identity, data: DirectionInput, direction_id: int | None) -> dict:
    actor.admin()
    with write(db):
        if db.scalar(select(Direction.id).where(Direction.name == data.name,
                                                Direction.id != (direction_id or 0))):
            raise Problem(409, "Направление с таким названием уже есть")
        if direction_id is None:
            row = Direction(**data.model_dump())
            db.add(row)
            db.flush()
        else:
            row = db.get(Direction, direction_id)
            if row is None:
                raise Problem(404, "Направление не найдено")
            row.name, row.active = data.name, data.active
        event(db, "direction_saved", actor=actor.id, detail=row.name)
        return {"id": row.id, "name": row.name, "active": row.active}


def team(db: Session, actor: Identity) -> list[dict]:
    actor.admin()
    return [{"id": user.id, "name": user.name, "login": user.login, "role": user.role, "active": user.active}
            for user in db.scalars(select(User).order_by(User.role, User.name))]


def change_user(db: Session, actor: Identity, user_id: int, data: TeamChange) -> None:
    actor.admin()
    with write(db):
        user = db.get(User, user_id)
        if user is None:
            raise Problem(404, "Участник не найден")
        if user.role != data.role:
            raise Problem(409, "Роль определяется при выдаче приглашения")
        if user.id == actor.id and not data.active:
            raise Problem(409, "Нельзя отключить свою учётную запись")
        user.name, user.active = data.name, data.active
        if not user.active:
            db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
            db.execute(update(Order).where(Order.reserved_by == user.id)
                       .values(status=State.AVAILABLE, reserved_by=None, offer_until=None))
        event(db, "user_updated", actor=actor.id, detail=f"#{user.id} · {user.name}")

