from datetime import datetime, timedelta
from io import BytesIO

from pypdf import PdfReader
import pytest
from sqlalchemy import func, select

from app.db import write
from app.models import Ledger, Order, Payment
from app.services.finance import week_bounds
from conftest import login, new_order


@pytest.mark.parametrize(("outcome", "amount"), [("full", 5001), ("partial", 2501)])
def test_one_accrual_one_payment_and_adjustment(demo, outcome, amount):
    app, _ = demo
    admin = login(demo, "admin01")
    worker = login(demo, "worker01")
    oid = new_order(admin)
    order = f"/api/orders/{oid}"
    assert worker.post(order + "/claim").status_code == 204
    assert worker.post(order + "/result", data={"comment": "Готово"}).status_code == 204
    if outcome == "partial":
        assert admin.post(order + "/review", json={"outcome": outcome}).status_code == 422
    data = {"outcome": outcome, "reason": "Часть задания подтверждена" if outcome == "partial" else ""}
    assert admin.post(order + "/review", json=data).status_code == 204
    assert admin.post(order + "/review", json=data).status_code == 409
    rows = worker.get("/api/ledger").json()
    assert len(rows) == 1 and rows[0]["amount"] == amount and rows[0]["kind"] == outcome
    endpoint = f"/api/ledger/{rows[0]['id']}/pay"
    first = admin.post(endpoint)
    assert first.status_code == 200 and admin.post(endpoint).json() == first.json()
    correction = admin.post("/api/ledger/adjustments", json={"user_id": 2, "amount": -100,
                                                              "reason": "Уточнение расчёта"})
    assert correction.status_code == 201
    assert admin.post(f"/api/ledger/{correction.json()['id']}/pay").status_code == 409
    with app.state.db() as db:
        assert db.scalar(select(func.count(Ledger.id)).where(Ledger.order_id == oid)) == 1
        assert db.scalar(select(func.count(Payment.id))) == 1
        assert db.get(Order, oid).accepted_at is not None


def test_week_bounds_ledger_totals_and_cyrillic_pdf(demo):
    app, _ = demo
    admin = login(demo, "admin01")
    worker = login(demo, "worker01")
    oid = new_order(admin)
    order = f"/api/orders/{oid}"
    assert worker.post(order + "/claim").status_code == 204
    assert worker.post(order + "/result", data={"comment": "Готово"}).status_code == 204
    assert admin.post(order + "/review", json={"outcome": "full"}).status_code == 204
    entry = worker.get("/api/ledger").json()[0]
    assert admin.post(f"/api/ledger/{entry['id']}/pay").status_code == 200
    params = {"week": "2026-11-18"}
    stamp = datetime(2026, 11, 18)
    monday, start, end = week_bounds(stamp.date(), "Europe/Moscow")
    assert monday.isoformat() == "2026-11-16"
    assert start.isoformat() == "2026-11-15T21:00:00" and end.isoformat() == "2026-11-22T21:00:00"
    with app.state.db() as db, write(db):
        db.get(Order, oid).accepted_at = start
        db.get(Ledger, entry["id"]).created_at = start
        db.scalar(select(Payment)).created_at = end - timedelta(microseconds=1)
        for amount, moment in [(400, start - timedelta(microseconds=1)), (-100, start), (999, end)]:
            db.add(Ledger(user_id=2, author_id=1, amount=amount, kind="adjustment", reason="Тест недели",
                          created_at=moment))
    report = admin.get("/api/reports/weekly", params=params)
    assert report.status_code == 200
    assert report.json()["total"] == {"count": 1, "full": 5001, "partial": 0, "adjustment": -100,
                                      "accrued": 4901, "paid": 5001, "due": -100}
    pdf = admin.get("/api/reports/weekly.pdf", params=params)
    assert pdf.status_code == 200 and len(pdf.content) > 10000
    document = PdfReader(BytesIO(pdf.content))
    assert document.metadata.title == document.metadata.author == "WorkHub"
    extracted = "".join(page.extract_text() for page in document.pages)
    assert all(value in extracted for value in ("WorkHub · Недельный отчёт", "Мира Седова", "Итого", "49.01 USD"))
    assert "Изменение баланса за неделю" in " ".join(extracted.split())

