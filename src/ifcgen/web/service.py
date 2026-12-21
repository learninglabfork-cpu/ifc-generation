"""Portal domain logic: every action is permission-checked by project role and recorded.

Rules enforced here, on top of the gate rules in :mod:`ifcgen.process`:

* **Role permissions per gate** come from the ``gate_permissions`` table.
* **Edit ownership:** saving the brief is checked per gate. A design lead cannot
  change the customer's targets (G0), and a customer contributor cannot change the facade (G3).
* **Approve only what was reviewed:** an approval needs a check run on the *current*
  brief version for that gate, so the approver has seen the evidence they approve.
* **Four-eyes:** with ``projects.four_eyes`` set, nobody may approve a gate whose
  inputs they changed since that gate was last approved.
* **Issue** needs the information manager role and current approvals for the stage.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Callable, Optional

from pydantic import ValidationError

from .. import process
from ..generator import GenerationReport, generate
from ..inputs import DesignBrief, Stage
from ..review import delivery_status, key_results, run_checks
from ..validate import check_ids, check_schema, summarise
from .db import RUN_CHECK_ROLES


class PortalError(Exception):
    status = 400


class Forbidden(PortalError):
    status = 403


class NotFound(PortalError):
    status = 404


class Conflict(PortalError):
    status = 409


class InvalidBrief(PortalError):
    status = 422

    def __init__(self, errors: list[dict]):
        self.errors = errors
        super().__init__("; ".join(f"{e['loc']}: {e['msg']}" for e in errors))


def _flatten(d: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(d, dict):
        out: dict[str, Any] = {}
        for k, v in d.items():
            out.update(_flatten(v, f"{prefix}{k}."))
        return out or {prefix[:-1]: {}}
    return {prefix[:-1]: d}


def gate_of_path(path: str) -> str:
    """Which gate owns a (leaf) brief path."""
    for g in process.GATES:
        for f in g.fields:
            if path == f or path.startswith(f + "."):
                return g.id
    return "G0"  # 'stage' and any unmapped top-level setting belong to the requirements gate


def validate_brief(data: dict) -> tuple[Optional[DesignBrief], list[dict]]:
    try:
        return DesignBrief.model_validate(data), []
    except ValidationError as e:
        return None, [{"loc": ".".join(str(x) for x in err["loc"]) or "brief", "msg": err["msg"]} for err in e.errors()]


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "project"


class Portal:
    def __init__(self, conn: sqlite3.Connection, data_dir: str | Path, clock: Callable[[], str] | None = None):
        self.db = conn
        self.data_dir = Path(data_dir)
        self.clock = clock or (lambda: _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat())

    # ------------------------------------------------------------------ helpers

    def _one(self, sql: str, *args) -> Optional[sqlite3.Row]:
        return self.db.execute(sql, args).fetchone()

    def _all(self, sql: str, *args) -> list[dict]:
        return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def audit(self, project_id: Optional[int], user_id: Optional[int], role: Optional[str], action: str, detail: str = ""):
        self.db.execute("INSERT INTO audit_log(project_id, user_id, role_code, action, detail, at) VALUES (?,?,?,?,?,?)",
                        (project_id, user_id, role, action, detail, self.clock()))

    def project(self, project_id: int) -> dict:
        row = self._one("SELECT * FROM projects WHERE id=?", project_id)
        if not row:
            raise NotFound(f"project {project_id} does not exist")
        return dict(row)

    def user(self, user_id: int) -> dict:
        row = self._one("SELECT * FROM users WHERE id=?", user_id)
        if not row:
            raise NotFound(f"user {user_id} does not exist")
        return dict(row)

    def roles_of(self, project_id: int, user_id: int) -> list[str]:
        return [r["role_code"] for r in self._all(
            "SELECT role_code FROM project_members WHERE project_id=? AND user_id=? ORDER BY role_code", project_id, user_id)]

    def allowed_roles(self, gate: str, action: str) -> list[str]:
        return [r["role_code"] for r in self._all(
            "SELECT role_code FROM gate_permissions WHERE gate=? AND action=?", gate, action)]

    def require(self, project_id: int, user_id: int, gate: str, action: str) -> str:
        """Return the role under which the user may perform ``action`` at ``gate``; raise otherwise."""
        mine = self.roles_of(project_id, user_id)
        allowed = RUN_CHECK_ROLES if action == "run_checks" else self.allowed_roles(gate, action)
        for r in mine:
            if r in allowed:
                return r
        who = self.user(user_id)["name"]
        verb = action.replace("_", " ")
        # Refused attempts are part of the record: they show the controls working.
        self.audit(project_id, user_id, ",".join(mine) or None, f"denied.{action}", f"{gate}: needs {', '.join(allowed)}")
        self.db.commit()
        raise Forbidden(f"{who} ({', '.join(mine) or 'not on this project'}) may not {verb} at {gate}; "
                        f"needs one of: {', '.join(allowed)}")

    # ------------------------------------------------------------------ users and projects

    def create_user(self, name: str, email: str, organisation: str) -> int:
        cur = self.db.execute("INSERT INTO users(name, email, organisation) VALUES (?,?,?)", (name, email, organisation))
        self.db.commit()
        return cur.lastrowid

    def create_project(self, name: str, created_by: int, members: list[tuple[int, str]], brief: dict,
                       description: str = "", four_eyes: bool = True) -> int:
        if self._one("SELECT 1 FROM projects WHERE name=?", name):
            raise Conflict(f"a project called '{name}' already exists")
        if not any(uid == created_by for uid, _ in members):
            raise PortalError("the person creating the project must be a member")
        cur = self.db.execute("INSERT INTO projects(name, description, four_eyes, created_by, created_at) VALUES (?,?,?,?,?)",
                              (name, description, int(four_eyes), created_by, self.clock()))
        pid = cur.lastrowid
        self.db.executemany("INSERT INTO project_members(project_id, user_id, role_code) VALUES (?,?,?)",
                            [(pid, uid, role) for uid, role in members])
        brief = {**brief, "project": {**brief.get("project", {}), "name": name}}
        role = self.roles_of(pid, created_by)[0]
        self._store_version(pid, brief, created_by, role, "Project created", changed=sorted(_flatten(brief)))
        self.audit(pid, created_by, role, "project.created", name)
        self.db.commit()
        return pid

    def add_member(self, project_id: int, by: int, user_id: int, role: str) -> None:
        if "INFO_MANAGER" not in self.roles_of(project_id, by):
            raise Forbidden("only the information manager can change the project team")
        self.db.execute("INSERT OR IGNORE INTO project_members(project_id, user_id, role_code) VALUES (?,?,?)",
                        (project_id, user_id, role))
        self.audit(project_id, by, "INFO_MANAGER", "member.added", f"{self.user(user_id)['name']} as {role}")
        self.db.commit()

    def list_projects(self) -> list[dict]:
        out = []
        for p in self._all("SELECT * FROM projects ORDER BY id"):
            st = self.status(p["id"])
            out.append({**p, "gates": [{"id": g["id"], "state": g["state"]} for g in st["gates"]],
                        "latest_issue": st["issues"][-1] if st["issues"] else None,
                        "maturity": st["maturity"], "brief_valid": st["brief_valid"]})
        return out

    # ------------------------------------------------------------------ brief versions

    def latest_version(self, project_id: int) -> dict:
        row = self._one("SELECT * FROM brief_versions WHERE project_id=? ORDER BY version_no DESC LIMIT 1", project_id)
        if not row:
            raise NotFound("project has no brief")
        return dict(row)

    def _store_version(self, pid: int, brief: dict, user_id: int, role: str, note: str, changed: list[str]) -> int:
        model, _errors = validate_brief(brief)
        bhash = process.brief_hash(model) if model else "invalid"
        n = (self._one("SELECT MAX(version_no) m FROM brief_versions WHERE project_id=?", pid)["m"] or 0) + 1
        gates = sorted({gate_of_path(p) for p in changed})
        cur = self.db.execute(
            "INSERT INTO brief_versions(project_id, version_no, brief_json, brief_hash, changed_paths, changed_gates, note,"
            " created_by, role_code, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (pid, n, json.dumps(brief), bhash, json.dumps(changed), json.dumps(gates), note, user_id, role, self.clock()))
        return cur.lastrowid

    def save_brief(self, project_id: int, user_id: int, brief: dict, note: str = "") -> dict:
        """Save a new brief version. Each changed input is checked against the edit right of the gate that owns it."""
        self.project(project_id)
        prev = json.loads(self.latest_version(project_id)["brief_json"])
        brief = {**brief, "project": {**brief.get("project", {}), "name": self.project(project_id)["name"]}}
        a, b = _flatten(prev), _flatten(brief)
        changed = sorted(p for p in set(a) | set(b) if a.get(p) != b.get(p))
        if not changed:
            raise Conflict("nothing changed")
        gates = sorted({gate_of_path(p) for p in changed})
        mine = self.roles_of(project_id, user_id)
        role = next((r for r in mine if all(r in self.allowed_roles(g, "edit") for g in gates)), None)
        if role is None:
            for g in gates:
                self.require(project_id, user_id, g, "edit")  # raises with a precise message
            raise Forbidden("no single role of yours may edit all of " + ", ".join(gates) + "; save them separately")
        _model, errors = validate_brief(brief)
        vid = self._store_version(project_id, brief, user_id, role, note, changed)
        self.audit(project_id, user_id, role, "brief.saved",
                   f"v{self.latest_version(project_id)['version_no']}: {', '.join(changed)}" + (" (invalid)" if errors else ""))
        self.db.commit()
        return {"version_id": vid, "changed": changed, "gates": gates, "errors": errors}

    # ------------------------------------------------------------------ decision log and status

    def decision_log(self, project_id: int) -> process.DecisionLog:
        log = process.DecisionLog()
        for d in self._all("SELECT d.*, u.name FROM decisions d JOIN users u ON u.id=d.decided_by "
                           "WHERE project_id=? ORDER BY d.id", project_id):
            log.decisions.append(process.Decision(gate=d["gate"], decision=d["decision"], by=d["name"], date=d["decided_at"],
                                                  fingerprint=d["fingerprint"], comment=d["comment"],
                                                  waivers=json.loads(d["waivers_json"])))
        for i in self._all("SELECT * FROM issues WHERE project_id=? ORDER BY id", project_id):
            log.issues.append(process.Issue(stage=i["stage"], revision=i["revision"], date=i["issued_at"],
                                            brief_hash="", file=i["file_path"]))
        return log

    def _checks_from_run(self, run_id: int) -> list[process.Check]:
        return [process.Check(r["check_id"], r["gate"], r["description"], bool(r["passed"]), r["detail"],
                              bool(r["blocking"]), bool(r["waivable"]))
                for r in self._all("SELECT * FROM check_results WHERE check_run_id=? ORDER BY id", run_id)]

    def latest_run(self, project_id: int, gate: str) -> Optional[dict]:
        row = self._one("SELECT r.*, u.name run_by_name FROM check_runs r JOIN users u ON u.id=r.run_by "
                        "WHERE project_id=? AND gate=? ORDER BY r.id DESC LIMIT 1", project_id, gate)
        return dict(row) if row else None

    def status(self, project_id: int) -> dict:
        p = self.project(project_id)
        v = self.latest_version(project_id)
        brief_data = json.loads(v["brief_json"])
        brief, errors = validate_brief(brief_data)
        log = self.decision_log(project_id)
        gates_out, fields, maturity, can_issue = [], [], {"assumed": 0, "provided": 0, "confirmed": 0}, {}
        decisions = self._all(
            "SELECT d.*, u.name decided_by_name FROM decisions d JOIN users u ON u.id=d.decided_by "
            "WHERE project_id=? ORDER BY d.id", project_id)
        checks: list[process.Check] = []
        runs = {g.id: self.latest_run(project_id, g.id) for g in process.GATES}
        for g in process.GATES:
            r = runs[g.id]
            if r and r["brief_version_id"] == v["id"]:
                checks += self._checks_from_run(r["id"])
        if brief:
            st = process.evaluate(brief, log, checks)
            for gs in st.gates:
                r = runs[gs.gate.id]
                last = next((d for d in reversed(decisions) if d["gate"] == gs.gate.id), None)
                gates_out.append({
                    "id": gs.gate.id, "title": gs.gate.title, "question": gs.gate.owner_question, "state": gs.state,
                    "unlocks": gs.gate.unlocks.value if gs.gate.unlocks else None,
                    "review_stage": gs.gate.review_stage.value,
                    "last_decision": last,
                    "check_run": ({"id": r["id"], "current": r["brief_version_id"] == v["id"], "passed": bool(r["passed"]),
                                   "run_at": r["run_at"], "run_by": r["run_by_name"]} if r else None),
                    "blockers": [c.__dict__ for c in gs.blockers] if r and r["brief_version_id"] == v["id"] else [],
                })
            fields = [{"path": f.path, "gate": f.gate, "value": f.value, "maturity": f.maturity} for f in st.fields]
            maturity = st.maturity()
            for s in Stage:
                ok, why = st.can_issue(s)
                can_issue[s.value] = {"ok": ok, "reasons": why}
        else:
            for g in process.GATES:
                gates_out.append({"id": g.id, "title": g.title, "question": g.owner_question, "state": "open",
                                  "unlocks": g.unlocks.value if g.unlocks else None, "review_stage": g.review_stage.value,
                                  "last_decision": None, "check_run": None, "blockers": []})
            for s in Stage:
                can_issue[s.value] = {"ok": False, "reasons": ["the brief is incomplete or invalid"]}
        members = self._all("SELECT m.user_id, m.role_code, u.name, u.organisation, r.name role_name, r.party "
                            "FROM project_members m JOIN users u ON u.id=m.user_id JOIN roles r ON r.code=m.role_code "
                            "WHERE project_id=? ORDER BY r.party, u.name", project_id)
        issues = self._all("SELECT i.*, u.name issued_by_name, b.version_no FROM issues i JOIN users u ON u.id=i.issued_by "
                           "JOIN brief_versions b ON b.id=i.brief_version_id WHERE i.project_id=? ORDER BY i.id", project_id)
        return {
            "project": p, "brief": brief_data, "brief_valid": brief is not None, "brief_errors": errors,
            "brief_hash": v["brief_hash"],
            "version": {k: v[k] for k in ("id", "version_no", "created_at", "note")} | {
                "changed_paths": json.loads(v["changed_paths"]), "created_by": self.user(v["created_by"])["name"],
                "role": v["role_code"]},
            "gates": gates_out, "fields": fields, "maturity": maturity, "can_issue": can_issue,
            "members": members, "issues": issues, "decisions": decisions,
        }

    # ------------------------------------------------------------------ checks

    def run_gate_checks(self, project_id: int, gate: str, user_id: int) -> dict:
        role = self.require(project_id, user_id, gate, "run_checks")
        v = self.latest_version(project_id)
        brief, errors = validate_brief(json.loads(v["brief_json"]))
        if not brief:
            raise InvalidBrief(errors)
        g = process.GATE_BY_ID[gate]
        checks, runs = run_checks(brief, gate)
        log = self.decision_log(project_id)
        st = process.evaluate(brief, log, checks)
        model_dir = self.data_dir / "models" / f"p{project_id}"
        model_dir.mkdir(parents=True, exist_ok=True)
        model_path = model_dir / f"v{v['version_no']}_{gate}_{g.review_stage.value}.ifc"
        model, _ = generate(brief.model_copy(update={"stage": g.review_stage}), delivery_status(brief, st, g.review_stage))
        model.write(str(model_path))
        report = runs[gate].report.as_dict()
        gate_checks = [c for c in checks if c.gate == gate]
        passed = not any(c.blocking and not c.passed for c in gate_checks)
        cur = self.db.execute(
            "INSERT INTO check_runs(project_id, brief_version_id, gate, stage, passed, report_json, model_path, run_by,"
            " role_code, run_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (project_id, v["id"], gate, g.review_stage.value, int(passed), json.dumps(report), str(model_path),
             user_id, role, self.clock()))
        run_id = cur.lastrowid
        self.db.executemany(
            "INSERT INTO check_results(check_run_id, check_id, gate, description, passed, blocking, waivable, detail)"
            " VALUES (?,?,?,?,?,?,?,?)",
            [(run_id, c.id, c.gate, c.description, int(c.passed), int(c.blocking), int(c.waivable), c.detail) for c in checks])
        failed = [c.id for c in gate_checks if not c.passed]
        self.audit(project_id, user_id, role, "checks.run", f"{gate} on v{v['version_no']}: "
                   + ("all passed" if not failed else "failed " + ", ".join(failed)))
        self.db.commit()
        return self.review(project_id, gate)

    def review(self, project_id: int, gate: str) -> dict:
        """Everything an approver needs for one gate: question, inputs, results, checks, model, comments."""
        g = process.GATE_BY_ID.get(gate)
        if not g:
            raise NotFound(f"unknown gate {gate}")
        st = self.status(project_id)
        v = self.latest_version(project_id)
        run = self.latest_run(project_id, gate)
        brief, _ = validate_brief(st["brief"])
        out = {
            "gate": next(x for x in st["gates"] if x["id"] == gate),
            "fields": [f for f in st["fields"] if f["gate"] == gate],
            "run": None, "checks": [], "results": [],
            "comments": self._all("SELECT c.*, u.name FROM comments c JOIN users u ON u.id=c.user_id "
                                  "WHERE project_id=? AND gate=? ORDER BY c.id", project_id, gate),
            "history": [d for d in st["decisions"] if d["gate"] == gate],
            "changes_since_approval": self._changes_since_approval(project_id, gate),
        }
        if run:
            report = json.loads(run["report_json"])
            out["run"] = {"id": run["id"], "current": run["brief_version_id"] == v["id"], "passed": bool(run["passed"]),
                          "run_at": run["run_at"], "run_by": run["run_by_name"], "role": run["role_code"],
                          "stage": run["stage"], "report": report,
                          "version_no": self._one("SELECT version_no FROM brief_versions WHERE id=?",
                                                  run["brief_version_id"])["version_no"]}
            out["checks"] = [c.__dict__ for c in self._checks_from_run(run["id"]) if c.gate == gate]
            if brief:
                rep = GenerationReport(**report)
                out["results"] = [{"label": k, "value": val} for k, val in key_results(brief, g, rep)]
        return out

    def _changes_since_approval(self, project_id: int, gate: str) -> list[dict]:
        last = self._one("SELECT MAX(brief_version_id) v FROM decisions WHERE project_id=? AND gate=? AND decision='approved'",
                         project_id, gate)["v"] or 0
        rows = self._all("SELECT b.*, u.name FROM brief_versions b JOIN users u ON u.id=b.created_by "
                         "WHERE project_id=? AND b.id>? ORDER BY b.id", project_id, last)
        return [{"version_no": r["version_no"], "by": r["name"], "user_id": r["created_by"], "role": r["role_code"],
                 "at": r["created_at"], "note": r["note"], "paths": json.loads(r["changed_paths"])}
                for r in rows if gate in json.loads(r["changed_gates"])]

    # ------------------------------------------------------------------ decisions

    def decide(self, project_id: int, gate: str, user_id: int, decision: str, comment: str = "",
               waivers: list[str] | None = None) -> dict:
        waivers = waivers or []
        if decision not in ("approved", "changes_requested"):
            raise PortalError("decision must be 'approved' or 'changes_requested'")
        action = "approve" if decision == "approved" else "request_changes"
        role = self.require(project_id, user_id, gate, action)
        if waivers:
            self.require(project_id, user_id, gate, "waive")
        v = self.latest_version(project_id)
        brief, errors = validate_brief(json.loads(v["brief_json"]))
        if not brief:
            raise InvalidBrief(errors)
        run = self.latest_run(project_id, gate)
        log = self.decision_log(project_id)
        name = self.user(user_id)["name"]
        if decision == "approved":
            if not run or run["brief_version_id"] != v["id"]:
                raise Conflict(f"run the {gate} checks on the current brief (v{v['version_no']}) before approving, "
                               "so the decision is based on the model you are approving")
            if self.project(project_id)["four_eyes"]:
                own = [c for c in self._changes_since_approval(project_id, gate) if c["user_id"] == user_id]
                if own:
                    raise Forbidden(f"four-eyes rule: {name} changed {gate} inputs in v{own[-1]['version_no']} "
                                    f"({', '.join(own[-1]['paths'][:4])}); another authorised person must approve")
            try:
                d = process.approve(brief, log, gate, name, self._checks_from_run(run["id"]), comment=comment,
                                    waivers=waivers, today=self.clock)
            except PermissionError as e:
                raise Conflict(str(e))
        else:
            if not comment.strip():
                raise PortalError("say what has to change")
            d = process.request_changes(brief, log, gate, name, comment)
            d.date = self.clock()
        self.db.execute(
            "INSERT INTO decisions(project_id, gate, decision, brief_version_id, check_run_id, fingerprint, waivers_json,"
            " comment, decided_by, role_code, decided_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (project_id, gate, decision, v["id"], run["id"] if run else None, d.fingerprint, json.dumps(waivers),
             comment, user_id, role, d.date))
        self.audit(project_id, user_id, role, f"gate.{decision}", f"{gate} on v{v['version_no']}"
                   + (f", waived {', '.join(waivers)}" if waivers else "") + (f": {comment}" if comment else ""))
        self.db.commit()
        return self.review(project_id, gate)

    def add_comment(self, project_id: int, gate: str, user_id: int, text: str, element_guid: str | None = None) -> None:
        role = self.require(project_id, user_id, gate, "comment")
        if not text.strip():
            raise PortalError("comment is empty")
        self.db.execute("INSERT INTO comments(project_id, gate, element_guid, text, user_id, role_code, created_at)"
                        " VALUES (?,?,?,?,?,?,?)", (project_id, gate, element_guid, text.strip(), user_id, role, self.clock()))
        t = text.strip()
        self.audit(project_id, user_id, role, "comment.added", f"{gate}: {t if len(t) <= 160 else t[:157] + '...'}")
        self.db.commit()

    # ------------------------------------------------------------------ issue

    def issue(self, project_id: int, stage: str, user_id: int) -> dict:
        s = Stage(stage)
        unlocking = process.gates_required_to_issue(s)[-1].id
        role = self.require(project_id, user_id, unlocking, "issue")
        v = self.latest_version(project_id)
        brief, errors = validate_brief(json.loads(v["brief_json"]))
        if not brief:
            raise InvalidBrief(errors)
        log = self.decision_log(project_id)
        st = process.evaluate(brief, log)
        ok, why = st.can_issue(s)
        if not ok:
            raise Conflict("cannot issue " + stage + ": " + "; ".join(why))
        n = (self._one("SELECT COUNT(*) n FROM issues WHERE project_id=?", project_id)["n"]) + 1
        rev = f"P{n:02d}"
        model, _ = generate(brief.model_copy(update={"stage": s}), delivery_status(brief, st, s, issued=True, revision=rev))
        problems = check_schema(model)
        ids_ok, lines = summarise(check_ids(model, s))
        if problems or not ids_ok:
            raise Conflict("generated model fails its checks: " + "; ".join(problems[:3] + [l for l in lines if "FAIL" in l]))
        out_dir = self.data_dir / "issued" / f"p{project_id}"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{_slug(self.project(project_id)['name'])}_{stage}_{rev}.ifc"
        model.write(str(path))
        self.db.execute("INSERT INTO issues(project_id, stage, revision, brief_version_id, file_path, issued_by, role_code,"
                        " issued_at) VALUES (?,?,?,?,?,?,?,?)",
                        (project_id, stage, rev, v["id"], str(path), user_id, role, self.clock()))
        self.audit(project_id, user_id, role, "stage.issued", f"{stage} {rev} from v{v['version_no']}")
        self.db.commit()
        return {"revision": rev, "stage": stage, "file": str(path)}

    # ------------------------------------------------------------------ read models

    def versions(self, project_id: int) -> list[dict]:
        rows = self._all("SELECT b.id, b.version_no, b.brief_hash, b.changed_paths, b.changed_gates, b.note, b.role_code,"
                         " b.created_at, u.name created_by FROM brief_versions b JOIN users u ON u.id=b.created_by"
                         " WHERE project_id=? ORDER BY b.version_no DESC", project_id)
        for r in rows:
            r["changed_paths"] = json.loads(r["changed_paths"])
            r["changed_gates"] = json.loads(r["changed_gates"])
        return rows

    def audit_trail(self, project_id: int) -> list[dict]:
        return self._all("SELECT a.*, u.name FROM audit_log a LEFT JOIN users u ON u.id=a.user_id "
                         "WHERE project_id=? ORDER BY a.id DESC", project_id)

    def permissions(self) -> dict:
        return {"roles": self._all("SELECT * FROM roles ORDER BY party, code"),
                "matrix": self._all("SELECT * FROM gate_permissions ORDER BY gate, action, role_code"),
                "run_checks": RUN_CHECK_ROLES}

    def run_model_path(self, project_id: int, run_id: int) -> Path:
        row = self._one("SELECT model_path FROM check_runs WHERE id=? AND project_id=?", run_id, project_id)
        if not row:
            raise NotFound("check run not found")
        return Path(row["model_path"])

    def issue_path(self, project_id: int, revision: str) -> Path:
        row = self._one("SELECT file_path FROM issues WHERE project_id=? AND revision=?", project_id, revision)
        if not row:
            raise NotFound("revision not found")
        return Path(row["file_path"])
