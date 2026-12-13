from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from io import BytesIO
from struct import unpack_from
from threading import Barrier
from zipfile import ZipFile

from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import func, select

from app.cli import reset_password
from app.db import Settings, write
from app.main import create_app
from app.models import Event, Ledger, Order, Payment, Review, State, User
from app.services.imports import COLUMNS
from conftest import login, new_order
from test_import import upload, workbook


def adjust(admin, amount, user_id=2):
    reply = admin.post("/api/ledger/adjustments", json={
        "user_id": user_id, "amount": amount, "reason": "Проверка остатка",
    })
    assert reply.status_code == 201
    return reply.json()["id"]


def pay(admin, entry):
    return admin.post(f"/api/ledger/{entry}/pay")


def race(first, second):
    ready = Barrier(2)

    def run(request):
        ready.wait(timeout=10)
        return request()

    with ThreadPoolExecutor(max_workers=2) as pool:
        return tuple(pool.map(run, (first, second)))


def test_payment_respects_net_balance_after_negative_adjustment(demo):
    app, _ = demo
    admin = login(demo, "admin01")
    worker = login(demo, "worker01")
    order = f"/api/orders/{new_order(admin, cost=20000, reward=10000)}"
    assert worker.post(order + "/claim").status_code == 204
    assert worker.post(order + "/result", data={"comment": "Готово"}).status_code == 204
    assert admin.post(order + "/review", json={"outcome": "full"}).status_code == 204
    base = worker.get("/api/ledger").json()[0]["id"]
    adjust(admin, -3000)
    smaller = adjust(admin, 2000)
    adjust(admin, 20000, user_id=3)

    initial = pay(admin, smaller)
    assert initial.status_code == 200
    assert pay(admin, smaller).json() == initial.json()
    blocked = pay(admin, base)
    assert blocked.status_code == 409, blocked.text
    with app.state.db() as db:
        assert db.scalar(select(func.sum(Payment.amount))) == 2000
        assert db.scalar(select(func.count(Event.id)).where(Event.action == "payment_recorded")) == 1

    adjust(admin, 3000)
    completion = pay(admin, base)
    assert completion.status_code == 200
    assert pay(admin, base).json() == completion.json()


def test_xlsx_rejects_subcent_text_without_partially_importing(demo):
    admin = login(demo, "admin01")
    data = workbook(list(COLUMNS.values()), [
        ["BEFORE", "Бюро", "Первая запись", "", "", "10.1000", 1, 0],
        ["INVALID", "Бюро", "Некорректная сумма", "", "", "1.000000000000000000000000000001", 1, 0],
        ["TINY", "Бюро", "Некорректная сумма", "", "", "1e-100", 0, 0],
        ["AFTER", "Бюро", "Последняя запись", "", "", 2, 1, 0],
    ])
    reply = upload(admin, data, True)
    assert reply.status_code == 422, reply.text
    assert [item["row"] for item in reply.json()["details"]] == [3, 4]
    assert admin.get("/api/orders").json() == []
    corrected = workbook(list(COLUMNS.values()), [
        ["BEFORE", "Бюро", "Первая запись", "", "", "10.1000", 1, 0],
    ])
    assert upload(admin, corrected, True).json()["new"] == 1
    assert admin.get("/api/orders").json()[0]["cost"] == 1010


def test_xlsx_with_corrupted_compressed_member_is_a_client_error(demo):
    app, _ = demo
    admin = login(demo, "admin01")
    client = TestClient(app, raise_server_exceptions=False)
    client.cookies.update(admin.cookies)
    client.headers.update(admin.headers)
    payload = bytearray(workbook(list(COLUMNS.values()), [
        ["ROW", "Бюро", "Заказ", "", "", 5, 2, 0],
    ]))
    with ZipFile(BytesIO(payload)) as archive:
        member = archive.getinfo("xl/workbook.xml")
    name_length, extra_length = unpack_from("<HH", payload, member.header_offset + 26)
    offset = member.header_offset + 30 + name_length + extra_length
    payload[offset] = 0x07  # Invalid DEFLATE block type in a generated workbook.
    reply = upload(client, bytes(payload), True)
    assert reply.status_code == 422, reply.text
    assert admin.get("/api/orders").json() == []


def test_concurrent_reviews_and_payment_over_independent_app_instances(demo):
    app, password = demo
    with app.state.db() as db, write(db):
        db.add(User(login="admin02", name="Второй администратор", role="admin",
                    password_hash=db.get(User, 1).password_hash))
    second_app = create_app(app.state.settings)
    try:
        admin = login(demo, "admin01")
        second = login((second_app, password), "admin02")
        worker = login(demo, "worker01")
        order_id = new_order(admin)
        order = f"/api/orders/{order_id}"
        assert worker.post(order + "/claim").status_code == 204
        assert worker.post(order + "/result", data={"comment": "Готово"}).status_code == 204
        full, partial = race(
            lambda: admin.post(order + "/review", json={"outcome": "full"}),
            lambda: second.post(order + "/review", json={"outcome": "partial", "reason": "Часть принята"}),
        )
        assert sorted([full.status_code, partial.status_code]) == [204, 409]
        with app.state.db() as db:
            entry = db.scalars(select(Ledger)).one()
            assert entry.amount == (5001 if full.status_code == 204 else 2501)
            assert db.scalars(select(Review)).one().outcome == entry.kind
            entry_id, amount = entry.id, entry.amount

        first, duplicate = race(lambda: pay(admin, entry_id), lambda: pay(second, entry_id))
        assert first.status_code == duplicate.status_code == 200
        assert first.json() == duplicate.json()
        with app.state.db() as db:
            assert db.scalars(select(Payment)).one().amount == amount
            assert db.scalar(select(func.count(Event.id)).where(Event.action == "payment_recorded")) == 1
    finally:
        second_app.state.db.kw["bind"].dispose()


def test_competing_payments_cannot_exceed_shared_balance(demo):
    app, password = demo
    admin = login(demo, "admin01")
    second_app = create_app(app.state.settings)
    try:
        second = login((second_app, password), "admin01")
        first_id = adjust(admin, 7000)
        second_id = adjust(admin, 7000)
        adjust(admin, -6000)
        first, other = race(lambda: pay(admin, first_id), lambda: pay(second, second_id))
        assert sorted([first.status_code, other.status_code]) == [200, 409]
        with app.state.db() as db:
            assert db.scalars(select(Payment)).one().amount == 7000
    finally:
        second_app.state.db.kw["bind"].dispose()


def test_sensitive_writes_require_role_session_and_csrf(demo):
    app, _ = demo
    admin = login(demo, "admin01")
    executor = login(demo, "worker01")
    anon = TestClient(app)
    order = f"/api/orders/{new_order(admin)}"
    entry = adjust(admin, 1000)
    no_csrf = {"X-CSRF-Token": ""}
    for route, body in [
        (order + "/review", {"json": {"outcome": "full"}}),
        (f"/api/ledger/{entry}/pay", {}),
        ("/api/ledger/adjustments", {"json": {"user_id": 2, "amount": 100, "reason": "Проверка"}}),
        ("/api/import", {"files": {"file": ("test.xlsx", b"demo")}}),
    ]:
        assert anon.post(route, **body).status_code == 401
        assert executor.post(route, **body).status_code == 403
        assert admin.post(route, headers=no_csrf, **body).status_code == 403
    assert executor.post(order + "/claim", headers=no_csrf).status_code == 403
    assert anon.post(order + "/claim").status_code == 401
    with app.state.db() as db:
        assert db.get(Order, int(order.rsplit("/", 1)[-1])).status == State.AVAILABLE
        assert db.scalar(select(func.count(Ledger.id))) == 1
        assert db.scalar(select(func.count(Payment.id))) == 0


def test_reset_password_revokes_the_old_cookie_for_mutations(demo):
    app, _ = demo
    admin = login(demo, "admin01")
    worker = login(demo, "worker01")
    order = f"/api/orders/{new_order(admin)}"
    with app.state.db() as db:
        reset_password(db, app.state.settings.data, "worker01")
    assert worker.get("/api/me").status_code == 401
    assert worker.post(order + "/claim").status_code == 401
    assert admin.get(order).json()["status"] == State.AVAILABLE


def test_weekly_pdf_uses_event_weeks_across_dst(demo):
    app, password = demo
    report_app = create_app(Settings(data=app.state.settings.data, timezone="America/New_York"))
    try:
        admin = login((report_app, password), "admin01")
        order_id = new_order(admin)
        # New York switched from UTC-5 to UTC-4 during this week.
        start = datetime(2025, 3, 3, 5)
        end = datetime(2025, 3, 10, 4)
        with app.state.db() as db, write(db):
            order = db.get(Order, order_id)
            order.status, order.assignee_id, order.accepted_at = State.ACCEPTED, 2, start
            entry = Ledger(user_id=2, author_id=1, order_id=order_id, kind="full", amount=5001, created_at=start)
            db.add(entry)
            db.flush()
            db.add(Payment(ledger_id=entry.id, author_id=1, amount=5001, created_at=end))
            db.add_all([
                Ledger(user_id=2, author_id=1, kind="adjustment", amount=400,
                       created_at=start - timedelta(microseconds=1)),
                Ledger(user_id=2, author_id=1, kind="adjustment", amount=-100,
                       created_at=end - timedelta(microseconds=1)),
                Ledger(user_id=2, author_id=1, kind="adjustment", amount=257, created_at=end),
            ])
        this_week = admin.get("/api/reports/weekly", params={"week": "2025-03-09"}).json()
        next_week = admin.get("/api/reports/weekly", params={"week": "2025-03-10"}).json()
        assert this_week["total"] == {"count": 1, "full": 5001, "partial": 0,
                                      "adjustment": -100, "accrued": 4901, "paid": 0, "due": 4901}
        assert next_week["total"] == {"count": 0, "full": 0, "partial": 0,
                                      "adjustment": 257, "accrued": 257, "paid": 5001, "due": -4744}
        for day, totals in [("2025-03-09", this_week["total"]), ("2025-03-10", next_week["total"])]:
            reply = admin.get("/api/reports/weekly.pdf", params={"week": day})
            assert reply.status_code == 200
            content = "".join(page.extract_text() for page in PdfReader(BytesIO(reply.content)).pages)
            totals_text = content.split("Итого", 1)[1].split()
            expected = [str(totals["count"])]
            for key in ("full", "partial", "adjustment", "accrued", "paid", "due"):
                expected.extend([f"{totals[key] / 100:.2f}", "USD"])
            assert totals_text == expected
    finally:
        report_app.state.db.kw["bind"].dispose()

def test_explicit_partial_payment_amount_is_not_silently_ignored(demo):
    app, _ = demo
    admin = login(demo, "admin01")
    entry = adjust(admin, 10000)
    reply = admin.post(f"/api/ledger/{entry}/pay", json={"amount": 7000})
    assert reply.status_code == 422, reply.text
    with app.state.db() as db:
        assert db.scalar(select(func.count(Payment.id))) == 0
