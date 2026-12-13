from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import now, write
from app.models import Invitation, LoginSession, User
from app.security import PASSWORDS, digest
from conftest import login


def test_session_cookie_and_logout(demo):
    app, password = demo
    client = TestClient(app, base_url="https://testserver")
    assert client.get("/api/me").status_code == 401
    assert client.post("/api/login", json={"login": "worker01", "password": "wrong"}).status_code == 401
    response = client.post("/api/login", json={"login": "worker01", "password": password})
    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert all(attribute in cookie for attribute in ("httponly", "secure", "samesite=lax"))
    assert "Пароль" not in response.text
    me = client.get("/api/me").json()
    assert me["role"] == "executor"
    assert client.post("/api/logout").status_code == 403
    assert client.post("/api/logout", headers={"X-CSRF-Token": me["csrf"]}).status_code == 204
    assert client.get("/api/me").status_code == 401
    with app.state.db() as db:
        assert db.scalar(select(LoginSession)) is None


def test_role_csrf_and_financial_visibility(demo):
    worker = login(demo, "worker01")
    assert worker.get("/api/team").status_code == 403
    assert worker.get("/api/reports/weekly", params={"week": "2026-11-16"}).status_code == 403
    assert worker.get("/api/ledger", params={"user_id": 3}).status_code == 403
    assert worker.get("/api/ledger").json() == []
    denied = worker.post("/api/directions", json={"name": "Другое"})
    assert denied.status_code == 403
    admin = login(demo, "admin01")
    assert admin.post("/api/directions", json={"name": "Другое"},
                      headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert admin.post("/api/directions", json={"name": "Другое"}).status_code == 201


def test_throttle_and_origin(demo):
    app, password = demo
    client = TestClient(app)
    assert client.post("/api/login", json={"login": "worker01", "password": password},
                       headers={"Origin": "https://example.invalid"}).status_code == 403
    for _ in range(5):
        assert client.post("/api/login", json={"login": "worker01", "password": "wrong"}).status_code == 401
    assert client.post("/api/login", json={"login": "worker01", "password": password}).status_code == 429


def test_invitation_hash_expiration_and_one_time_use(demo):
    app, password = demo
    admin = login(demo, "admin01")
    created = admin.post("/api/invitations", json={"name": "Кира Мельник", "hours": 2})
    assert created.status_code == 201
    token = created.json()["token"]
    with app.state.db() as db:
        row = db.get(Invitation, digest(token))
        assert row is not None and row.token_hash != token
    stranger = TestClient(app)
    assert stranger.post("/api/register", json={"login": "invitee", "password": password,
                                                "token": token}).status_code == 201
    assert stranger.post("/api/register", json={"login": "invitee2", "password": password,
                                                "token": token}).status_code == 410
    with app.state.db() as db:
        user = db.scalar(select(User).where(User.login == "invitee"))
        assert user.password_hash.startswith("$argon2id$") and PASSWORDS.verify(user.password_hash, password)
    another = admin.post("/api/invitations", json={"name": "Соня Гранова"}).json()["token"]
    with app.state.db() as db, write(db):
        db.get(Invitation, digest(another)).expires = now() - timedelta(seconds=1)
    assert stranger.post("/api/register", json={"login": "lateuser", "password": password,
                                                "token": another}).status_code == 410


def test_direction_and_team_management(demo):
    admin = login(demo, "admin01")
    worker = login(demo, "worker01")
    assert len(admin.get("/api/team").json()) == 3
    response = admin.put("/api/directions/1", json={"name": "Аналитика", "active": False})
    assert response.status_code == 200 and not response.json()["active"]
    assert worker.get("/api/directions").json() == []
    response = admin.put("/api/team/2", json={"name": "Мира Седова", "active": False, "role": "executor"})
    assert response.status_code == 204
    assert worker.get("/api/me").status_code == 401
    assert admin.put("/api/team/1", json={"name": "Марк Берестов", "active": False, "role": "admin"}).status_code == 409

