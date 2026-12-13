from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from sqlalchemy import select

from ..db import Problem
from ..models import Event, User
from ..schemas import Adjustment, DirectionInput, TeamChange
from ..security import Identity, admin_read, admin_write, identity
from ..services import admin, finance, imports
from ..services.orders import utc

router = APIRouter(prefix="/api")


@router.get("/directions")
def directions(request: Request, actor: Identity = Depends(identity)) -> list[dict]:
    with request.app.state.db() as db:
        return admin.list_directions(db, actor)


@router.post("/directions", status_code=201)
def create_direction(data: DirectionInput, request: Request, actor: Identity = Depends(admin_write)) -> dict:
    with request.app.state.db() as db:
        return admin.save_direction(db, actor, data, None)


@router.put("/directions/{direction_id}")
def edit_direction(direction_id: int, data: DirectionInput, request: Request,
                   actor: Identity = Depends(admin_write)) -> dict:
    with request.app.state.db() as db:
        return admin.save_direction(db, actor, data, direction_id)


@router.get("/team")
def team(request: Request, actor: Identity = Depends(admin_read)) -> list[dict]:
    with request.app.state.db() as db:
        return admin.team(db, actor)


@router.put("/team/{user_id}", status_code=204)
def update_team(user_id: int, data: TeamChange, request: Request, actor: Identity = Depends(admin_write)) -> None:
    with request.app.state.db() as db:
        admin.change_user(db, actor, user_id, data)


@router.get("/ledger")
def ledger(request: Request, user_id: int | None = None, actor: Identity = Depends(identity)) -> list[dict]:
    with request.app.state.db() as db:
        return finance.ledger(db, actor, user_id)


@router.post("/ledger/adjustments", status_code=201)
def adjustment(data: Adjustment, request: Request, actor: Identity = Depends(admin_write)) -> dict:
    with request.app.state.db() as db:
        return {"id": finance.adjustment(db, actor, data)}


@router.post("/ledger/{entry_id}/pay")
def pay(entry_id: int, request: Request, actor: Identity = Depends(admin_write),
        payload: dict | None = None) -> dict:
    if payload:
        raise Problem(422, "Выплату можно отметить только на полную сумму записи, без указания суммы")
    with request.app.state.db() as db:
        return {"payment_id": finance.pay(db, actor, entry_id)}


@router.post("/import")
def import_sheet(request: Request, file: Annotated[UploadFile, File()],
                 actor: Identity = Depends(admin_write), commit: bool = False,
                 columns: Annotated[str, Form(max_length=2000)] = "") -> dict:
    parsed = imports.parse(file.file.read(imports.MAX_XLSX + 1), imports.mapping(columns))
    with request.app.state.db() as db:
        result = imports.import_orders(db, actor, parsed, commit)
    if commit and result["errors"]:
        from fastapi.responses import JSONResponse
        return JSONResponse(result, status_code=422)
    return result


ReportDate = Annotated[date, Query(ge=date(2000, 1, 1), le=date(2100, 12, 31))]


@router.get("/reports/weekly")
def weekly(week: ReportDate, request: Request, actor: Identity = Depends(admin_read)) -> dict:
    with request.app.state.db() as db:
        return finance.weekly(db, week, request.app.state.settings.timezone)


@router.get("/reports/weekly.pdf")
def export(week: ReportDate, request: Request, actor: Identity = Depends(admin_read)) -> Response:
    with request.app.state.db() as db:
        report = finance.weekly(db, week, request.app.state.settings.timezone)
    return Response(finance.pdf(report), media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="workhub-{report["start"]}.pdf"' })


@router.get("/events")
def events(request: Request, actor: Identity = Depends(admin_read)) -> list[dict]:
    with request.app.state.db() as db:
        query = select(Event, User.name).outerjoin(User).order_by(Event.id.desc()).limit(250)
        return [{"id": row.id, "action": row.action, "actor": name, "order_id": row.order_id,
                 "detail": row.detail, "created_at": utc(row.created_at)} for row, name in db.execute(query)]
