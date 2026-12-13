from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db import now, write
from app.main import create_app
from app.models import Event, Ledger, Order, State, Submission
from conftest import login, new_order


def test_order_edit_state_history_and_file(demo):
    app, _ = demo
    admin = login(demo, "admin01")
    executor = login(demo, "worker01")
    other = login(demo, "worker02")
    order_id = new_order(admin)
    order = f"/api/orders/{order_id}"
    editable = {key: value for key, value in admin.get(order).json().items() if key in
                ("external_id", "direction_id", "client", "title", "description", "requirements", "cost", "reward", "priority")}
    editable["title"] = "Обновить выгрузку «Таль»"
    assert admin.put(order, json=editable).status_code == 200
    assert executor.get("/api/orders", params={"query": "ТАЛЬ"}).json()[0]["id"] == order_id
    assert admin.post(order + "/review", json={"outcome": "full"}).status_code == 409
    assert executor.post(order + "/result", data={"comment": "Результат"}).status_code == 409
    assert executor.post(order + "/claim").status_code == 204
    assert admin.put(order, json=editable).status_code == 409
    assert other.get(order).status_code == 404
    assert executor.post(order + "/result", files={"file": ("fake.png", b"not an image")}).status_code == 422
    document = "Демонстрационный результат".encode()
    assert executor.post(order + "/result", data={"comment": "Первая версия"},
                         files={"file": ("result.txt", document, "text/plain")}).status_code == 204
    sub = admin.get(order).json()["submissions"][0]
    url = f"{order}/attachments/{sub['id']}"
    assert admin.get(url).content == document
    assert other.get(url).status_code == 404
    assert executor.get(url).headers["content-disposition"].startswith("attachment")
    assert admin.post(order + "/review", json={"outcome": "rework", "reason": "Исправьте строку"}).status_code == 204
    assert executor.get(order).json()["submissions"][0]["review"]["reason"] == "Исправьте строку"
    with app.state.db() as db:
        assert db.scalar(select(func.count(Ledger.id))) == 0
    assert executor.post(order + "/result", data={"comment": "Вторая версия"}).status_code == 204
    assert admin.post(order + "/review", json={"outcome": "full"}).status_code == 204
    assert executor.post(order + "/result", data={"comment": "Третья версия"}).status_code == 409
    assert admin.post(order + "/close").status_code == 204
    assert admin.get(order).json()["status"] == "CLOSED"
    assert admin.put(order, json={**editable, "title": "Правка закрытого заказа"}).status_code == 409
    closed = admin.get(order).json()
    assert closed["title"] == editable["title"] and closed["reward"] == editable["reward"]
    with app.state.db() as db:
        assert db.scalar(select(func.count(Submission.id))) == 2
        assert db.scalar(select(func.count(Ledger.id))) == 1


def test_two_http_clients_claim_one_sqlite_order(demo):
    app, _ = demo
    admin = login(demo, "admin01")
    a = login(demo, "worker01")
    b = login(demo, "worker02")
    order_id = new_order(admin)
    barrier = Barrier(2)
    engine = app.state.db.kw["bind"]
    connection_ids = set()

    def claim(client):
        with engine.connect() as connection:
            connection_ids.add(id(connection.connection.driver_connection))
            barrier.wait(timeout=10)
            return client.post(f"/api/orders/{order_id}/claim").status_code

    with ThreadPoolExecutor(max_workers=2) as workers:
        left, right = workers.map(claim, [a, b])
    assert len(connection_ids) == 2 and sorted([left, right]) == [204, 409]
    with app.state.db() as db:
        record = db.get(Order, order_id)
        assert record.status == State.IN_PROGRESS
        assert record.assignee_id == (2 if left == 204 else 3)
        assert db.scalar(select(func.count(Event.id)).where(Event.action == "order_claimed")) == 1


def test_offer_single_reservation_access_accept_decline(demo):
    admin = login(demo, "admin01")
    first = login(demo, "worker01")
    second = login(demo, "worker02")
    order = new_order(admin)
    spare = new_order(admin, external_id="REQ-02", priority=0)
    offer = first.post("/api/orders/offer").json()["order"]
    assert offer["id"] == order and offer["status"] == "OFFERED" and offer["offer_until"]
    assert first.post("/api/orders/offer").json()["order"]["id"] == order
    assert second.get(f"/api/orders/{order}").status_code == 404
    assert second.post(f"/api/orders/{order}/offer/true").status_code == 409
    assert second.post(f"/api/orders/{order}/claim").status_code == 409
    assert second.post("/api/orders/offer").json()["order"]["id"] == spare
    assert second.post(f"/api/orders/{spare}/offer/false").status_code == 204
    assert first.get(f"/api/orders/{spare}").json()["status"] == "AVAILABLE"
    assert first.post(f"/api/orders/{order}/offer/true").status_code == 204
    assert first.get(f"/api/orders/{order}").json()["assignee_id"] == 2


def test_expired_offer_rejoins_pool_after_app_restart(demo):
    app, _ = demo
    admin = login(demo, "admin01")
    first = login(demo, "worker01")
    second = login(demo, "worker02")
    order = new_order(admin)
    assert first.post("/api/orders/offer").json()["order"]["id"] == order
    with app.state.db() as db, write(db):
        db.get(Order, order).offer_until = now() - timedelta(seconds=1)
    app.state.db.kw["bind"].dispose()
    restarted = create_app(app.state.settings)
    try:
        with TestClient(restarted, cookies=first.cookies, headers=first.headers) as old:
            assert old.post(f"/api/orders/{order}/offer/true").status_code == 409
        with TestClient(restarted, cookies=second.cookies, headers=second.headers) as next_worker:
            assert next_worker.get("/api/orders").json()[0]["status"] == "AVAILABLE"
            assert next_worker.post(f"/api/orders/{order}/claim").status_code == 204
        with restarted.state.db() as db:
            assert db.scalar(select(func.count(Event.id)).where(Event.action == "offer_expired")) == 1
    finally:
        restarted.state.db.kw["bind"].dispose()


def test_review_rejection_and_explicit_cancel(demo):
    admin = login(demo, "admin01")
    worker = login(demo, "worker01")
    order = f"/api/orders/{new_order(admin)}"
    assert admin.post(order + "/close").status_code == 409
    assert worker.post(order + "/claim").status_code == 204
    assert worker.post(order + "/result", data={"comment": "Передано"}).status_code == 204
    assert admin.post(order + "/cancel", json={"reason": "Отмена"}).status_code == 409
    assert admin.post(order + "/review", json={"outcome": "rejected", "reason": "Не выполнено"}).status_code == 204
    assert admin.get(order).json()["status"] == "CANCELLED"
    assert worker.get("/api/ledger").json() == []


def test_executor_cannot_submit_on_behalf_of_colleague(demo):
    admin = login(demo, "admin01")
    worker = login(demo, "worker01")
    other = login(demo, "worker02")
    order = f"/api/orders/{new_order(admin)}"
    assert worker.post(order + "/claim").status_code == 204
    assert other.post(order + "/result", data={"comment": "Чужой заказ"}).status_code == 404
