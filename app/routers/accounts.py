from pathlib import Path

from fastapi import APIRouter, Depends, Request, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import delete

from ..db import Problem, write
from ..models import LoginSession
from ..schemas import Credentials, InviteInput, Registration
from ..security import (COOKIE, SESSION_TTL, Identity, admin_write, authenticate, client_origin,
                        identity, invite, mutation, register)

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))


@router.get("/", include_in_schema=False)
def workspace(request: Request):
    try:
        identity(request)
    except Problem as error:
        if error.status != 401:
            raise
        return templates.TemplateResponse(request, "login.html")
    return templates.TemplateResponse(request, "workspace.html")


@router.get("/join", include_in_schema=False)
def join_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {"register": True})


@router.post("/api/login")
def login(request: Request, response: Response, data: Credentials) -> dict:
    client_origin(request)
    ip = request.client.host if request.client else "unknown"
    with request.app.state.db() as db:
        token = authenticate(db, data, ip, request.cookies.get(COOKIE, ""))
    response.set_cookie(COOKIE, token, httponly=True, secure=request.url.scheme == "https",
                        samesite="lax", max_age=int(SESSION_TTL.total_seconds()))
    return {"ok": True}


@router.post("/api/logout", status_code=204)
def logout(request: Request, actor: Identity = Depends(mutation)) -> Response:
    with request.app.state.db() as db, write(db):
        db.execute(delete(LoginSession).where(LoginSession.token_hash == actor.token_hash))
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, httponly=True, samesite="lax", secure=request.url.scheme == "https")
    return response


@router.get("/api/me")
def me(actor: Identity = Depends(identity)) -> dict:
    return {"id": actor.id, "name": actor.name, "role": actor.role, "csrf": actor.csrf}


@router.post("/api/invitations", status_code=201)
def create_invitation(data: InviteInput, request: Request, actor: Identity = Depends(admin_write)) -> dict:
    with request.app.state.db() as db:
        return invite(db, actor, data)


@router.post("/api/register", status_code=201)
def register_invited(data: Registration, request: Request) -> dict:
    client_origin(request)
    with request.app.state.db() as db:
        register(db, data)
    return {"ok": True}

