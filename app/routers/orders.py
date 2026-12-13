from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse

from ..db import Problem
from ..models import State, Submission
from ..schemas import Note, OrderInput, ReviewInput
from ..security import Identity, admin_write, identity, mutation
from ..services import attachments, orders

router = APIRouter(prefix="/api/orders")


@router.get("")
def listing(request: Request, query: Annotated[str, Query(max_length=120)] = "",
            status: State | None = None, mine: bool = False, direction: int | None = None,
            actor: Identity = Depends(identity)) -> list[dict]:
    with request.app.state.db() as db:
        return orders.listing(db, actor, query, status, mine, direction)


@router.post("", status_code=201)
def create(data: OrderInput, request: Request, actor: Identity = Depends(admin_write)) -> dict:
    with request.app.state.db() as db:
        return orders.save(db, actor, data)


@router.post("/offer")
def offer(request: Request, actor: Identity = Depends(mutation)) -> dict:
    with request.app.state.db() as db:
        order_id = orders.offer(db, actor, request.app.state.settings.offer_seconds)
        return {"order": orders.details(db, actor, order_id) if order_id else None}


@router.get("/{order_id}")
def detail(order_id: int, request: Request, actor: Identity = Depends(identity)) -> dict:
    with request.app.state.db() as db:
        return orders.details(db, actor, order_id)


@router.put("/{order_id}")
def edit(order_id: int, data: OrderInput, request: Request, actor: Identity = Depends(admin_write)) -> dict:
    with request.app.state.db() as db:
        return orders.save(db, actor, data, order_id)


@router.post("/{order_id}/claim", status_code=204)
def claim(order_id: int, request: Request, actor: Identity = Depends(mutation)) -> None:
    with request.app.state.db() as db:
        orders.claim(db, actor, order_id)


@router.post("/{order_id}/offer/{decision}", status_code=204)
def offer_decision(order_id: int, decision: bool, request: Request, actor: Identity = Depends(mutation)) -> None:
    with request.app.state.db() as db:
        orders.offer_decision(db, actor, order_id, decision)


@router.post("/{order_id}/release", status_code=204)
def release(order_id: int, data: Note, request: Request, actor: Identity = Depends(mutation)) -> None:
    with request.app.state.db() as db:
        orders.release(db, actor, order_id, data.reason)


@router.post("/{order_id}/result", status_code=204)
def result(order_id: int, request: Request, actor: Identity = Depends(mutation),
           comment: Annotated[str, Form(max_length=10000)] = "",
           file: Annotated[UploadFile | None, File()] = None) -> None:
    actor.executor()
    comment = comment.strip()
    if not comment and not file:
        raise Problem(422, "Добавьте комментарий или вложение")
    location, data = None, {}
    if file is not None:
        location, data = attachments.store(request.app.state.settings.data, file.filename or "",
                                           file.file.read(attachments.MAX_FILE + 1))
    try:
        with request.app.state.db() as db:
            orders.submit(db, actor, order_id, comment, data)
    except Exception:
        if location is not None:
            location.unlink(missing_ok=True)
        raise


@router.get("/{order_id}/attachments/{submission_id}")
def download(order_id: int, submission_id: int, request: Request,
             actor: Identity = Depends(identity)) -> Response:
    with request.app.state.db() as db:
        order = orders.details(db, actor, order_id)
        if actor.role != "admin" and order["assignee_id"] != actor.id:
            raise Problem(404, "Вложение не найдено")
        result = db.get(Submission, submission_id)
        if not result or result.order_id != order_id or not result.file_key:
            raise Problem(404, "Вложение не найдено")
        location = request.app.state.settings.data / "attachments" / result.file_key
        if not location.is_file():
            raise Problem(404, "Вложение не найдено")
        return FileResponse(location, media_type=result.file_type, filename=result.file_name)


@router.post("/{order_id}/review", status_code=204)
def review(order_id: int, data: ReviewInput, request: Request, actor: Identity = Depends(admin_write)) -> None:
    with request.app.state.db() as db:
        orders.review(db, actor, order_id, data, request.app.state.settings.partial_bps)


@router.post("/{order_id}/cancel", status_code=204)
def cancel(order_id: int, data: Note, request: Request, actor: Identity = Depends(admin_write)) -> None:
    with request.app.state.db() as db:
        orders.finish(db, actor, order_id, close=False, reason=data.reason)


@router.post("/{order_id}/close", status_code=204)
def close(order_id: int, request: Request, actor: Identity = Depends(admin_write)) -> None:
    with request.app.state.db() as db:
        orders.finish(db, actor, order_id, close=True)

