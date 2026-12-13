from pathlib import Path
from secrets import token_urlsafe

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest

from app.db import Settings, write
from app.main import create_app
from app.models import Direction, User
from app.security import PASSWORDS


@pytest.fixture(scope="session")
def test_password():
    password = token_urlsafe(18)
    return password, PASSWORDS.hash(password)


@pytest.fixture()
def demo(tmp_path, monkeypatch, test_password):
    password, password_hash = test_password
    monkeypatch.setenv("WORKHUB_DATA", str(tmp_path))
    command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")
    app = create_app(Settings(data=tmp_path))
    engine = app.state.db.kw["bind"]
    with app.state.db() as db, write(db):
        db.add_all([
            User(login="admin01", name="Марк Берестов", role="admin", password_hash=password_hash),
            User(login="worker01", name="Мира Седова", role="executor", password_hash=password_hash),
            User(login="worker02", name="Лев Власов", role="executor", password_hash=password_hash),
            Direction(name="Аналитика"),
        ])
    yield app, password
    engine.dispose()


def login(demo, name):
    app, password = demo
    client = TestClient(app)
    response = client.post("/api/login", json={"login": name, "password": password})
    assert response.status_code == 200
    client.headers["X-CSRF-Token"] = client.get("/api/me").json()["csrf"]
    return client


def new_order(admin, **kwargs):
    response = admin.post("/api/orders", json={
        "external_id": "REQ-01", "direction_id": 1, "client": "Бюро Меридиана",
        "title": "Проверить демонстрационный каталог", "cost": 10001,
        "reward": 5001, "priority": 2, **kwargs,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]

