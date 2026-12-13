from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from sqlalchemy import func, select

from app.db import now, write
from app.models import Event, Ledger, Order, State, Submission
from conftest import login, new_order


def test_executor_can_release_only_own_unsubmitted_order(demo):
    app, _ = demo
    admin = login(demo, "admin01")
    worker = login(demo, "worker01")
    other = login(demo, "worker02")
    order_id = new_order(admin)
    order = f"/api/orders/{order_id}"
    reason = {"reason": "Не успеваю в срок"}
    assert worker.post(order + "/claim").status_code == 204
    assert worker.post(order + "/release", json=reason, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert worker.post(order + "/release", json={"reason": " "}).status_code == 422
    assert admin.post(order + "/release", json=reason).status_code == 403
    assert other.post(order + "/release", json=reason).status_code == 404
    assert worker.post(order + "/release", json=reason).status_code == 204
    with app.state.db() as db:
        row = db.get(Order, order_id)
        assert (row.status, row.assignee_id) == (State.AVAILABLE, None)
        entry = db.scalars(select(Event).where(Event.action == "order_released")).one()
        assert (entry.actor_id, entry.order_id, entry.detail) == (2, order_id, reason["reason"])
        assert db.scalar(select(func.count(Ledger.id))) == 0
    assert other.post(order + "/claim").status_code == 204
    assert other.post(order + "/result", data={"comment": "Готово"}).status_code == 204
    assert other.post(order + "/release", json=reason).status_code == 409
    assert admin.post(order + "/review", json={"outcome": "full"}).status_code == 204
    assert other.post(order + "/release", json=reason).status_code == 409


def test_release_and_submission_race(demo):
    app, _ = demo
    admin = login(demo, "admin01")
    first = login(demo, "worker01")
    second = login(demo, "worker01")
    order_id = new_order(admin)
    order = f"/api/orders/{order_id}"
    assert first.post(order + "/claim").status_code == 204
    ready = Barrier(2)

    def release():
        ready.wait(timeout=10)
        return first.post(order + "/release", json={"reason": "Недоступен"}).status_code

    def submit():
        ready.wait(timeout=10)
        return second.post(order + "/result", data={"comment": "Готово"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        left, right = pool.submit(release), pool.submit(submit)
        released, submitted = left.result(), right.result()
    assert sorted((released, submitted)) == [204, 409]
    with app.state.db() as db:
        row = db.get(Order, order_id)
        assert (row.status, row.assignee_id) == ((State.AVAILABLE, None) if released == 204 else (State.IN_REVIEW, 2))
        assert db.scalar(select(func.count(Submission.id))) == int(submitted == 204)
        assert db.scalar(select(func.count(Ledger.id))) == 0


def test_recently_declined_offer_skips_to_next_priority_then_expires(demo):
    app, _ = demo
    admin = login(demo, "admin01")
    worker = login(demo, "worker01")
    other = login(demo, "worker02")
    high = new_order(admin, external_id="P1", priority=5)
    low = new_order(admin, external_id="P3", priority=1)
    mid = new_order(admin, external_id="P2", priority=3)
    offer = "/api/orders/offer"
    for order_id in (high, mid, low):
        assert worker.post(offer).json()["order"]["id"] == order_id
        assert worker.post(f"/api/orders/{order_id}/offer/false").status_code == 204
    assert worker.post(offer).json()["order"] is None
    assert other.post(offer).json()["order"]["id"] == high
    assert other.post(f"/api/orders/{high}/offer/false").status_code == 204
    with app.state.db() as db, write(db):
        for entry in db.scalars(select(Event).where(Event.action == "offer_declined", Event.actor_id == 2)):
            entry.created_at = now() - timedelta(seconds=app.state.settings.offer_seconds + 1)
    assert worker.post(offer).json()["order"]["id"] == high


def test_canceling_unfinished_and_closing_accepted_have_separate_effects(demo):
    admin = login(demo, "admin01")
    worker = login(demo, "worker01")
    cancelled = f"/api/orders/{new_order(admin, external_id='CANCEL')}"
    closed = f"/api/orders/{new_order(admin, external_id='CLOSE')}"
    reason = {"reason": "Заказ снят"}
    assert admin.post(cancelled + "/close").status_code == 409
    assert admin.post(cancelled + "/cancel", json=reason).status_code == 204
    assert admin.get(cancelled).json()["status"] == "CANCELLED"
    assert worker.post(closed + "/claim").status_code == 204
    assert worker.post(closed + "/result", data={"comment": "Готово"}).status_code == 204
    assert admin.post(closed + "/review", json={"outcome": "full"}).status_code == 204
    assert admin.post(closed + "/cancel", json=reason).status_code == 409
    entry = worker.get("/api/ledger").json()[0]
    assert admin.post(f"/api/ledger/{entry['id']}/pay").status_code == 200
    before = worker.get("/api/ledger").json()
    assert before[0]["paid_amount"] == before[0]["amount"] == 5001
    assert admin.post(closed + "/close").status_code == 204
    assert admin.get(closed).json()["status"] == "CLOSED"
    assert worker.get("/api/ledger").json() == before
