"""FastAPI app for the delivery portal.

Run:  ifcgen-portal  (or: uvicorn ifcgen.web.app:app)
Data: $IFCGEN_DATA (default ./data): SQLite database, draft models, issued files.

Identity: the demo identifies the acting person by the ``X-User-Id`` header
(chosen in the UI's "Acting as" menu). This is a stand-in for real sign-in:
put the app behind your identity provider before using it with real data.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..inputs import DesignBrief
from . import db as dbm
from .mesh import element_properties, model_meshes
from .service import InvalidBrief, Portal, PortalError

STATIC = Path(__file__).parent / "static"


class BriefIn(BaseModel):
    brief: dict
    note: str = ""


class ProjectIn(BaseModel):
    name: str
    description: str = ""
    brief: dict
    members: list[tuple[int, str]]


class DecisionIn(BaseModel):
    decision: str
    comment: str = ""
    waivers: list[str] = []


class CommentIn(BaseModel):
    text: str
    element_guid: Optional[str] = None


class IssueIn(BaseModel):
    stage: str


class MemberIn(BaseModel):
    user_id: int
    role: str


def create_app(data_dir: str | Path | None = None) -> FastAPI:
    data = Path(data_dir or os.environ.get("IFCGEN_DATA", "data")).resolve()
    conn = dbm.connect(data / "ifcgen.sqlite3")
    dbm.init(conn)
    portal = Portal(conn, data)
    lock = threading.Lock()  # one writer at a time; sqlite3 connection is shared

    app = FastAPI(title="ifcgen delivery portal")
    app.state.portal = portal

    @app.exception_handler(PortalError)
    async def _portal_error(_req: Request, exc: PortalError):
        body = {"detail": str(exc)}
        if isinstance(exc, InvalidBrief):
            body["errors"] = exc.errors
        return JSONResponse(body, status_code=exc.status)

    def acting_user(x_user_id: Optional[int] = Header(default=None)) -> int:
        if x_user_id is None:
            raise HTTPException(401, "choose who you are acting as")
        portal.user(x_user_id)
        return x_user_id

    # ---- reference data
    @app.get("/api/users")
    def users():
        return portal._all("SELECT * FROM users ORDER BY organisation, name")

    @app.get("/api/permissions")
    def permissions():
        return portal.permissions()

    @app.get("/api/schema")
    def schema():
        return DesignBrief.model_json_schema()

    @app.get("/api/me")
    def me(uid: int = Depends(acting_user)):
        u = portal.user(uid)
        u["projects"] = portal._all("SELECT project_id, role_code FROM project_members WHERE user_id=?", uid)
        return u

    # ---- projects
    @app.get("/api/projects")
    def projects():
        with lock:
            return portal.list_projects()

    @app.post("/api/projects")
    def create_project(body: ProjectIn, uid: int = Depends(acting_user)):
        with lock:
            pid = portal.create_project(body.name, uid, body.members, body.brief, body.description)
            return portal.status(pid)

    @app.get("/api/projects/{pid}")
    def project(pid: int):
        with lock:
            return portal.status(pid)

    @app.get("/api/projects/{pid}/versions")
    def versions(pid: int):
        return portal.versions(pid)

    @app.get("/api/projects/{pid}/audit")
    def audit(pid: int):
        return portal.audit_trail(pid)

    @app.put("/api/projects/{pid}/brief")
    def save_brief(pid: int, body: BriefIn, uid: int = Depends(acting_user)):
        with lock:
            result = portal.save_brief(pid, uid, body.brief, body.note)
            return {"saved": result, "status": portal.status(pid)}

    @app.post("/api/projects/{pid}/members")
    def add_member(pid: int, body: MemberIn, uid: int = Depends(acting_user)):
        with lock:
            portal.add_member(pid, uid, body.user_id, body.role)
            return portal.status(pid)

    # ---- gates
    @app.get("/api/projects/{pid}/gates/{gate}")
    def review(pid: int, gate: str):
        with lock:
            return portal.review(pid, gate)

    @app.post("/api/projects/{pid}/gates/{gate}/checks")
    def run_checks(pid: int, gate: str, uid: int = Depends(acting_user)):
        with lock:
            return portal.run_gate_checks(pid, gate, uid)

    @app.post("/api/projects/{pid}/gates/{gate}/decision")
    def decide(pid: int, gate: str, body: DecisionIn, uid: int = Depends(acting_user)):
        with lock:
            return portal.decide(pid, gate, uid, body.decision, body.comment, body.waivers)

    @app.post("/api/projects/{pid}/gates/{gate}/comments")
    def comment(pid: int, gate: str, body: CommentIn, uid: int = Depends(acting_user)):
        with lock:
            portal.add_comment(pid, gate, uid, body.text, body.element_guid)
            return portal.review(pid, gate)

    # ---- models and issues
    @app.get("/api/projects/{pid}/runs/{run_id}/mesh")
    def mesh(pid: int, run_id: int):
        return model_meshes(portal.run_model_path(pid, run_id))

    @app.get("/api/projects/{pid}/runs/{run_id}/elements/{guid}")
    def element(pid: int, run_id: int, guid: str):
        return element_properties(portal.run_model_path(pid, run_id), guid)

    @app.get("/api/projects/{pid}/runs/{run_id}/model.ifc")
    def run_ifc(pid: int, run_id: int):
        p = portal.run_model_path(pid, run_id)
        return FileResponse(p, media_type="application/x-step", filename=p.name)

    @app.post("/api/projects/{pid}/issues")
    def issue(pid: int, body: IssueIn, uid: int = Depends(acting_user)):
        with lock:
            return portal.issue(pid, body.stage, uid)

    @app.get("/api/projects/{pid}/issues/{rev}/model.ifc")
    def issued_ifc(pid: int, rev: str):
        p = portal.issue_path(pid, rev)
        return FileResponse(p, media_type="application/x-step", filename=p.name)

    @app.get("/api/projects/{pid}/issues/{rev}/mesh")
    def issued_mesh(pid: int, rev: str):
        return model_meshes(portal.issue_path(pid, rev))

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    return app


def __getattr__(name: str):
    # `uvicorn ifcgen.web.app:app` works without creating a database on plain import.
    if name == "app":
        return create_app()
    raise AttributeError(name)


def main() -> None:
    import argparse

    import uvicorn

    ap = argparse.ArgumentParser(description="Run the ifcgen delivery portal")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--data", default=os.environ.get("IFCGEN_DATA", "data"))
    a = ap.parse_args()
    uvicorn.run(create_app(a.data), host=a.host, port=a.port)
