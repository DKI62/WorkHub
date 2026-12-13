from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from io import BytesIO
from pathlib import Path
from threading import Barrier
from zoneinfo import ZoneInfo

from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Text
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.cli import DIRECTIONS
from app.db import Problem, write
from app.models import Direction, Event, Ledger, Order, Payment, State
from app.security import Identity
from app.services.orders import claim
from conftest import login, new_order
from test_import import upload


def test_order_claim_through_two_independent_database_connections(demo):
    app, _ = demo
    with app.state.db() as db, write(db):
        order = Order(source="test", external_id="SQL-RACE", direction_id=1,
                      client="Бюро Меридиана", title="Демонстрационный заказ", cost=200, reward=100)
        db.add(order)
        db.flush()
        order_id = order.id
    engine = app.state.db.kw["bind"]
    gate = Barrier(2)

    def attempt(user_id):
        with engine.connect() as connection:
            connection_id = id(connection.connection.driver_connection)
            with Session(bind=connection) as db:
                gate.wait(timeout=10)
                try:
                    claim(db, Identity(user_id, "Исполнитель", "executor", "", ""), order_id)
                    return user_id, connection_id, 204
                except Problem as problem:
                    return user_id, connection_id, problem.status

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, (2, 3)))
    assert len({connection_id for _, connection_id, _ in results}) == 2
    assert sorted(status for _, _, status in results) == [204, 409]
    winner = next(user_id for user_id, _, status in results if status == 204)
    with app.state.db() as db:
        order = db.get(Order, order_id)
        assert order.assignee_id == winner and order.status == State.IN_PROGRESS
        assert db.scalar(select(func.count(Event.id)).where(Event.order_id == order_id)) == 1


def test_existing_xlsx_to_report_and_payment(demo):
    app, _ = demo
    with app.state.db() as db, write(db):
        db.add_all(Direction(name=name) for name in DIRECTIONS if name != "Аналитика")
    admin = login(demo, "admin01")
    a = login(demo, "worker01")
    b = login(demo, "worker02")
    xlsx = (Path(__file__).resolve().parents[1] / "examples" / "sample-orders.xlsx").read_bytes()
    preview = upload(admin, xlsx).json()
    assert (preview["new"], preview["duplicates"], preview["errors"]) == (21, 0, 0)
    assert upload(admin, xlsx, True).json()["committed"]
    assert upload(admin, xlsx, True).json()["duplicates"] == 21
    entries = admin.get("/api/orders", params={"query": "XLS-01-01"}).json()
    assert len(entries) == 1
    summary = entries[0]
    url = f"/api/orders/{summary['id']}"
    assert a.post(url + "/claim").status_code == 204
    assert b.post(url + "/claim").status_code == 409
    assert a.post(url + "/result", data={"comment": "Готово"}).status_code == 204
    assert admin.post(url + "/review", json={"outcome": "rework", "reason": "Уточните вывод"}).status_code == 204
    assert a.post(url + "/result", data={"comment": "Вывод уточнён"}).status_code == 204
    approval = {"outcome": "full"}
    assert admin.post(url + "/review", json=approval).status_code == 204
    accrued = a.get("/api/ledger").json()
    assert len(accrued) == 1 and accrued[0]["amount"] == summary["reward"]
    accepted = datetime.fromisoformat(admin.get(url).json()["accepted_at"])
    week = accepted.astimezone(ZoneInfo(app.state.settings.timezone)).date().isoformat()
    report = admin.get("/api/reports/weekly", params={"week": week}).json()
    assert report["total"]["full"] == summary["reward"]
    response = admin.get("/api/reports/weekly.pdf", params={"week": week})
    assert response.status_code == 200
    assert "Мира Седова" in PdfReader(BytesIO(response.content)).pages[0].extract_text()
    assert admin.post(url + "/review", json=approval).status_code == 409
    payment = f"/api/ledger/{accrued[0]['id']}/pay"
    first = admin.post(payment).json()
    assert admin.post(payment).json() == first
    with app.state.db() as db:
        assert db.scalar(select(func.count(Order.id))) == 21
        assert db.scalar(select(func.count(Ledger.id))) == 1
        assert db.scalar(select(func.count(Payment.id))) == 1


def test_large_imported_queue_remains_searchable(demo):
    app, _ = demo
    admin = login(demo, "admin01")
    with app.state.db() as db, write(db):
        db.add_all(Order(source="test", external_id=f"PAGE-{n:04d}", direction_id=1,
                         client="Бюро", title="Сверка", description="Подробности в карточке",
                         cost=200, reward=100) for n in range(501))
    queue = admin.get("/api/orders").json()
    assert len(queue) == 501
    assert all("description" not in entry and "requirements" not in entry for entry in queue)
    detail = admin.get(f"/api/orders/{queue[-1]['id']}").json()
    assert detail["description"] == "Подробности в карточке"


def test_result_rejects_annotated_pdf_but_accepts_plain_pdf(demo):
    admin = login(demo, "admin01")
    worker = login(demo, "worker01")
    order = f"/api/orders/{new_order(admin)}"
    assert worker.post(order + "/claim").status_code == 204
    active = BytesIO()
    pdf = PdfWriter()
    pdf.add_blank_page(width=72, height=72)
    pdf.add_annotation(page_number=0, annotation=Text(rect=(2, 2, 20, 20), text="Пример пометки"))
    pdf.write(active)
    bad = worker.post(order + "/result", files={"file": ("active.pdf", active.getvalue())})
    assert bad.status_code == 422
    plain = BytesIO()
    pdf = PdfWriter()
    pdf.add_blank_page(width=72, height=72)
    pdf.write(plain)
    good = worker.post(order + "/result", files={"file": ("plain.pdf", plain.getvalue())})
    assert good.status_code == 204
