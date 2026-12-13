from datetime import UTC, date, datetime, time, timedelta
from io import BytesIO
import os
from pathlib import Path
from threading import Lock
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Spacer, Table, TableStyle, Paragraph
from reportlab.lib.styles import ParagraphStyle
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..db import Problem, write
from ..models import Ledger, Payment, User
from ..schemas import Adjustment
from ..security import Identity
from .orders import event, utc


def ledger(db: Session, actor: Identity, user_id: int | None) -> list[dict]:
    if actor.role != "admin":
        if user_id is not None and user_id != actor.id:
            raise Problem(403, "Начисления другого пользователя закрыты")
        user_id = actor.id
    query = (select(Ledger, Payment, User.name).join(User, User.id == Ledger.user_id)
             .outerjoin(Payment, Payment.ledger_id == Ledger.id).order_by(Ledger.id.desc()))
    if user_id is not None:
        query = query.where(Ledger.user_id == user_id)
    return [{
        "id": entry.id, "user_id": entry.user_id, "name": name, "order_id": entry.order_id,
        "kind": entry.kind, "currency": entry.currency, "amount": entry.amount,
        "reason": entry.reason, "created_at": utc(entry.created_at),
        "payment_id": payment.id if payment else None, "paid_at": utc(payment.created_at) if payment else None,
        "paid_amount": payment.amount if payment else 0,
    } for entry, payment, name in db.execute(query)]


def adjustment(db: Session, actor: Identity, data: Adjustment) -> int:
    actor.admin()
    with write(db):
        user = db.get(User, data.user_id)
        if user is None or user.role != "executor":
            raise Problem(404, "Исполнитель не найден")
        entry = Ledger(user_id=user.id, author_id=actor.id, kind="adjustment",
                       amount=data.amount, reason=data.reason)
        db.add(entry)
        db.flush()
        event(db, "ledger_adjusted", actor=actor.id, detail=f"#{entry.id}: {data.reason}")
        return entry.id


def pay(db: Session, actor: Identity, entry_id: int) -> int:
    actor.admin()
    with write(db):
        entry = db.get(Ledger, entry_id)
        if entry is None:
            raise Problem(404, "Начисление не найдено")
        existing = db.scalar(select(Payment).where(Payment.ledger_id == entry_id))
        if existing:
            return existing.id
        if entry.amount <= 0:
            raise Problem(409, "Выплата возможна по положительному начислению")
        balance = db.scalar(
            select(func.coalesce(func.sum(Ledger.amount), 0) - func.coalesce(func.sum(Payment.amount), 0))
            .select_from(Ledger)
            .outerjoin(Payment, Payment.ledger_id == Ledger.id)
            .where(Ledger.user_id == entry.user_id, Ledger.currency == entry.currency)
        )
        if entry.amount > balance:
            raise Problem(409, "Сумма выплаты превышает доступный остаток с учётом корректировок")
        payment = Payment(ledger_id=entry.id, author_id=actor.id, amount=entry.amount)
        db.add(payment)
        db.flush()
        event(db, "payment_recorded", actor=actor.id, order=entry.order_id, detail=f"#{payment.id}")
        return payment.id


def week_bounds(week: date, timezone: str) -> tuple[date, datetime, datetime]:
    first = week - timedelta(days=week.weekday())
    local = ZoneInfo(timezone)
    start = datetime.combine(first, time.min, local).astimezone(UTC).replace(tzinfo=None)
    end = datetime.combine(first + timedelta(days=7), time.min, local).astimezone(UTC).replace(tzinfo=None)
    return first, start, end


FIELDS = ("count", "full", "partial", "adjustment", "accrued", "paid", "due")


def weekly(db: Session, week: date, timezone: str) -> dict:
    monday, start, end = week_bounds(week, timezone)
    with db.begin():
        if db.get_bind().dialect.name == "sqlite":
            db.execute(text("BEGIN"))
        rows = {user.id: {"name": user.name, **dict.fromkeys(FIELDS, 0)} for user in db.scalars(
            select(User).where(User.role == "executor").order_by(User.name))}
        entries = select(Ledger, User.name).join(User, User.id == Ledger.user_id)
        for entry, name in db.execute(entries.where(Ledger.created_at >= start, Ledger.created_at < end)):
            totals = rows.setdefault(entry.user_id, {"name": name, **dict.fromkeys(FIELDS, 0)})
            totals[entry.kind] += entry.amount
            totals["count"] += int(entry.kind != "adjustment")
            totals["accrued"] += entry.amount
        query = (select(Payment.amount, Ledger.user_id, User.name).select_from(Payment).join(Ledger, Ledger.id == Payment.ledger_id).join(User, User.id == Ledger.user_id)
                 .where(Payment.created_at >= start, Payment.created_at < end))
        for amount, user_id, name in db.execute(query):
            rows.setdefault(user_id, {"name": name, **dict.fromkeys(FIELDS, 0)})["paid"] += amount
    for user in rows.values():
        user["due"] = user["accrued"] - user["paid"]
    return {
        "start": monday.isoformat(), "end": (monday + timedelta(days=6)).isoformat(),
        "timezone": timezone, "rows": sorted(rows.values(), key=lambda row: row["name"]),
        "total": {field: sum(row[field] for row in rows.values()) for field in FIELDS},
    }


FONT_LOCK = Lock()


def pdf(report: dict) -> bytes:
    configured = os.getenv("WORKHUB_PDF_FONT")
    windows = Path(os.getenv("WINDIR", "C:/Windows"))
    candidates = [Path(configured)] if configured else [
        windows / "Fonts" / "arial.ttf", Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")]
    font = next((path for path in candidates if path.is_file()), None)
    if font is None:
        raise Problem(503, "Укажите путь к Unicode TTF в WORKHUB_PDF_FONT")
    family = "WorkHubCyrillic"
    with FONT_LOCK:
        if family not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(family, str(font)))
    out = BytesIO()
    doc = SimpleDocTemplate(out, pagesize=landscape(A4), title="WorkHub", author="WorkHub",
                            leftMargin=32, rightMargin=32, topMargin=32, bottomMargin=32)
    heading = ParagraphStyle("ReportHeading", fontName=family, fontSize=23, leading=29)
    caption = ParagraphStyle("ReportCaption", fontName=family, fontSize=10, leading=16)
    cell_style = ParagraphStyle("Cell", fontName=family, fontSize=9, leading=12)
    from xml.sax.saxutils import escape

    def cells(name: str, row: dict) -> list:
        amounts = [f"{'-' if row[key] < 0 else ''}{abs(row[key]) // 100:,}.{abs(row[key]) % 100:02d} USD"
                   .replace(",", " ") for key in FIELDS[1:]]
        return [Paragraph(escape(name), cell_style), str(row["count"]), *amounts]

    delta_header = Paragraph(
        "Изменение баланса<br/>за неделю",
        ParagraphStyle("DeltaHeader", parent=cell_style, alignment=2),
    )
    table = Table([
        ["Исполнитель", "Заказы", "Полные", "Частичные", "Корректировки", "Начислено", "Выплачено", delta_header],
        *[cells(row["name"], row) for row in report["rows"]],
        cells("Итого", report["total"]),
    ], colWidths=[149, 53, 85, 85, 90, 95, 95, 100], repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), family), ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e1ede8")),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#e1ede8")),
        ("LINEBELOW", (0, 0), (-1, -1), .35, colors.HexColor("#d2ded9")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 4),
    ]))
    generated = datetime.now(ZoneInfo(report["timezone"])).strftime("%d.%m.%Y %H:%M")
    doc.build([
        Paragraph("WorkHub · Недельный отчёт", heading),
        Paragraph(f'{report["start"]} — {report["end"]} · Сформирован {generated}.', caption),
        Paragraph("Изменение баланса за неделю — начисления с корректировками минус выплаты за этот период.", caption),
        Spacer(1, 14), table,
    ])
    return out.getvalue()
