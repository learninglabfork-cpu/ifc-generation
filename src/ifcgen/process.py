"""Quality-gated delivery process.

Data quality rises in steps. At each step the system does everything it can
automatically, and the customer makes the decisions only they can make:

    G0  Requirements agreed   →  scope, identity, acceptance targets
    G1  Massing approved      →  footprint, storeys          → feasibility may be issued
    G2  Envelope approved     →  wall / slab build-up        → concept may be issued
    G3  Facade approved       →  glazing, materials          → developed may be issued

Every input value has a *maturity*:

    assumed    system default, nobody has looked at it          (lowest)
    provided   entered in the brief, not yet confirmed
    confirmed  covered by a current customer approval            (highest)

An approval stores a fingerprint of the values it covers *and of every value
approved at earlier gates*. Change any of them and that approval and all later
ones become stale automatically, so an upstream change can never slip through
unseen. Drafts can be generated at any time. Issuing needs current approvals.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from pydantic import BaseModel, Field

from .inputs import DesignBrief, Stage

# --------------------------------------------------------------------------- gate definitions


@dataclass(frozen=True)
class Gate:
    id: str
    title: str
    owner_question: str  # the decision put to the customer, in their words
    fields: tuple[str, ...]  # brief fields the customer confirms (dotted paths)
    unlocks: Optional[Stage]  # stage that may be issued once this gate is approved
    review_stage: Stage  # stage of the draft model shown at this gate
    must_provide: tuple[str, ...] = ()  # may not stay at a system default, even if approved


GATES: tuple[Gate, ...] = (
    Gate(
        "G0", "Requirements agreed",
        "Is this the right project, and are these the targets the design will be judged against?",
        ("project.name", "project.site_name", "project.building_name", "project.occupancy", "ifc_schema",
         "location", "requirements"),
        unlocks=None, review_stage=Stage.FEASIBILITY,
        must_provide=("project.name",),
    ),
    Gate(
        "G1", "Massing approved",
        "Is this the building you want: outline, number of storeys, floor-to-floor height and resulting area?",
        ("footprint", "storeys.count", "storeys.height"),
        unlocks=Stage.FEASIBILITY, review_stage=Stage.FEASIBILITY,
        must_provide=("footprint", "storeys.count", "storeys.height"),
    ),
    Gate(
        "G2", "Envelope approved",
        "Are the wall and slab build-ups right? (They set net area and clear height.)",
        ("envelope.wall_thickness", "envelope.slab_thickness"),
        unlocks=Stage.CONCEPT, review_stage=Stage.CONCEPT,
    ),
    Gate(
        "G3", "Facade approved",
        "Is the glazing (amount, window size, sill) and the material choice right?",
        ("envelope.window_to_wall_ratio", "envelope.window_width", "envelope.sill_height",
         "envelope.wall_material", "envelope.slab_material"),
        unlocks=Stage.DEVELOPED, review_stage=Stage.DEVELOPED,
    ),
)
GATE_BY_ID = {g.id: g for g in GATES}


def gates_up_to(gate_id: str) -> list[Gate]:
    idx = [g.id for g in GATES].index(gate_id)
    return list(GATES[: idx + 1])


def gates_required_to_issue(stage: Stage) -> list[Gate]:
    last = next(g for g in GATES if g.unlocks == stage)
    return gates_up_to(last.id)


# --------------------------------------------------------------------------- provenance


def _value(brief: DesignBrief, path: str) -> Any:
    obj: Any = brief
    for part in path.split("."):
        obj = getattr(obj, part)
    return obj.model_dump(mode="json") if isinstance(obj, BaseModel) else (obj.value if hasattr(obj, "value") else obj)


def is_provided(brief: DesignBrief, path: str) -> bool:
    """True if the user wrote this value in the brief (pydantic tracks explicitly set fields)."""
    obj: Any = brief
    for part in path.split("."):
        if not isinstance(obj, BaseModel) or part not in obj.model_fields_set:
            return False
        obj = getattr(obj, part)
    if isinstance(obj, BaseModel):  # a block counts as provided only if it sets something
        return bool(obj.model_fields_set)
    return True


def fingerprint(brief: DesignBrief, gate_id: str) -> str:
    """Hash of every value confirmed at ``gate_id`` and all earlier gates (cumulative)."""
    values = {p: _value(brief, p) for g in gates_up_to(gate_id) for p in g.fields}
    payload = json.dumps({"gate": gate_id, "values": values}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def brief_hash(brief: DesignBrief) -> str:
    return hashlib.sha256(brief.model_dump_json(exclude={"stage"}).encode()).hexdigest()[:16]


# --------------------------------------------------------------------------- decision log


class Decision(BaseModel):
    gate: str
    decision: str = Field(pattern="^(approved|changes_requested)$")
    by: str
    date: str
    fingerprint: str
    comment: str = ""
    waivers: list[str] = []  # requirement checks the customer accepts as failing


class Issue(BaseModel):
    stage: str
    revision: str
    date: str
    brief_hash: str
    file: str


class DecisionLog(BaseModel):
    decisions: list[Decision] = []
    issues: list[Issue] = []

    @staticmethod
    def path_for(brief_path: str | Path) -> Path:
        p = Path(brief_path)
        return p.with_name(p.stem + ".decisions.json")

    @classmethod
    def load(cls, brief_path: str | Path) -> "DecisionLog":
        p = cls.path_for(brief_path)
        return cls.model_validate_json(p.read_text()) if p.exists() else cls()

    def save(self, brief_path: str | Path) -> Path:
        p = self.path_for(brief_path)
        p.write_text(self.model_dump_json(indent=2) + "\n")
        return p

    def latest(self, gate_id: str) -> Optional[Decision]:
        for d in reversed(self.decisions):
            if d.gate == gate_id:
                return d
        return None

    def next_revision(self) -> str:
        return f"P{len(self.issues) + 1:02d}"


# --------------------------------------------------------------------------- automatic checks per gate


@dataclass
class Check:
    id: str
    gate: str
    description: str
    passed: bool
    detail: str
    blocking: bool = True  # blocking checks must pass (or be waived, if waivable) before approval
    waivable: bool = False  # customer requirement checks can be waived; technical checks cannot


def requirement_checks(brief: DesignBrief, achieved_wwr: Optional[float]) -> list[Check]:
    r, out = brief.requirements, []
    gfa, height = brief.gross_floor_area, brief.building_height
    if r.gfa_min is not None or r.gfa_max is not None:
        lo, hi = r.gfa_min or 0, r.gfa_max or float("inf")
        out.append(Check("req.gfa", "G1", f"GFA within customer target {lo:g}–{hi:g} m²", lo <= gfa <= hi,
                         f"GFA = {gfa:,.0f} m²", waivable=True))
    if r.max_height is not None:
        out.append(Check("req.height", "G1", f"Building height ≤ {r.max_height:g} m", height <= r.max_height + 1e-9,
                         f"height = {height:.2f} m", waivable=True))
    if (r.wwr_min is not None or r.wwr_max is not None) and achieved_wwr is not None:
        lo, hi = r.wwr_min or 0, r.wwr_max if r.wwr_max is not None else 1
        out.append(Check("req.wwr", "G3", f"Achieved window-to-wall ratio within {lo:.2f}–{hi:.2f}", lo <= achieved_wwr <= hi,
                         f"achieved WWR = {achieved_wwr:.3f}", waivable=True))
    return out


def completeness_checks(brief: DesignBrief) -> list[Check]:
    out = []
    for g in GATES:
        for p in g.must_provide:
            ok = is_provided(brief, p)
            out.append(Check(f"input.{p}", g.id, f"'{p}' entered by the customer (no default allowed)", ok,
                             "provided" if ok else "missing: only the customer can supply this"))
    if not brief.requirements.model_fields_set:
        out.append(Check("input.requirements", "G0", "Customer acceptance targets defined", False,
                         "no targets: the design cannot be checked against intent", blocking=False))
    return out


def model_checks(gate: Gate, schema_issues: list[str], ids_ok: bool, ids_lines: list[str]) -> list[Check]:
    return [
        Check(f"ifc.schema.{gate.id}", gate.id, "IFC schema and EXPRESS rules", not schema_issues,
              f"{len(schema_issues)} issues"),
        Check(f"ifc.ids.{gate.id}", gate.id, f"IDS for stage '{gate.review_stage.value}'", ids_ok,
              "; ".join(l for l in ids_lines if l.startswith("[FAIL]")) or "all specifications pass"),
    ]


# --------------------------------------------------------------------------- status evaluation


@dataclass
class FieldState:
    path: str
    gate: str
    value: Any
    maturity: str  # assumed | provided | confirmed


@dataclass
class GateState:
    gate: Gate
    state: str  # approved | stale | changes_requested | open
    decision: Optional[Decision]
    checks: list[Check] = field(default_factory=list)

    @property
    def blockers(self) -> list[Check]:
        waived = set(self.decision.waivers) if self.decision and self.state == "approved" else set()
        return [c for c in self.checks if c.blocking and not c.passed and c.id not in waived]


@dataclass
class ProcessStatus:
    brief: DesignBrief
    gates: list[GateState]
    fields: list[FieldState]

    def gate(self, gate_id: str) -> GateState:
        return next(g for g in self.gates if g.gate.id == gate_id)

    def can_issue(self, stage: Stage) -> tuple[bool, list[str]]:
        reasons = []
        for g in gates_required_to_issue(stage):
            gs = self.gate(g.id)
            if gs.state != "approved":
                reasons.append(f"{g.id} {g.title}: {gs.state}")
        return (not reasons), reasons

    def next_gate(self) -> Optional[GateState]:
        return next((g for g in self.gates if g.state != "approved"), None)

    def maturity(self, upto_gate: Optional[str] = None) -> dict[str, int]:
        ids = {g.id for g in (gates_up_to(upto_gate) if upto_gate else GATES)}
        counts = {"assumed": 0, "provided": 0, "confirmed": 0}
        for f in self.fields:
            if f.gate in ids:
                counts[f.maturity] += 1
        return counts


def evaluate(brief: DesignBrief, log: DecisionLog, checks: list[Check] | None = None) -> ProcessStatus:
    checks = checks or []
    gate_states: list[GateState] = []
    upstream_ok = True
    for g in GATES:
        d = log.latest(g.id)
        if d is None:
            state = "open"
        elif d.decision == "changes_requested":
            state = "changes_requested"
        elif d.fingerprint != fingerprint(brief, g.id) or not upstream_ok:
            state = "stale"  # inputs changed since approval, or an earlier gate is no longer approved
        else:
            state = "approved"
        gate_states.append(GateState(g, state, d, [c for c in checks if c.gate == g.id]))
        upstream_ok = upstream_ok and state == "approved"

    approved = {gs.gate.id for gs in gate_states if gs.state == "approved"}
    fields = []
    for g in GATES:
        for p in g.fields:
            if g.id in approved:
                m = "confirmed"
            elif is_provided(brief, p):
                m = "provided"
            else:
                m = "assumed"
            fields.append(FieldState(p, g.id, _value(brief, p), m))
    return ProcessStatus(brief, gate_states, fields)


def approve(brief: DesignBrief, log: DecisionLog, gate_id: str, by: str, checks: list[Check],
            comment: str = "", waivers: list[str] | None = None, today: Callable[[], str] | None = None) -> Decision:
    """Record a customer approval. Refuses if earlier gates are not current or a blocking check fails unwaived."""
    if gate_id not in GATE_BY_ID:
        raise ValueError(f"unknown gate {gate_id}")
    waivers = waivers or []
    status = evaluate(brief, log, checks)
    for g in gates_up_to(gate_id)[:-1]:
        if status.gate(g.id).state != "approved":
            raise PermissionError(f"{g.id} ({g.title}) must be approved and current before {gate_id}")
    gate_checks = [c for c in checks if c.gate == gate_id]
    bad_waivers = [w for w in waivers if not any(c.id == w and c.waivable and not c.passed for c in gate_checks)]
    if bad_waivers:
        raise PermissionError(f"cannot waive {bad_waivers}: only failing customer-requirement checks of {gate_id} are waivable")
    if waivers and not comment:
        raise PermissionError("a waiver needs a comment explaining why the deviation is accepted")
    blockers = [c for c in gate_checks if c.blocking and not c.passed and c.id not in waivers]
    if blockers:
        lines = "\n".join(f"  - {c.id}: {c.description} ({c.detail})" + (" [waivable]" if c.waivable else "") for c in blockers)
        raise PermissionError(f"{gate_id} has blocking checks:\n{lines}")
    d = Decision(gate=gate_id, decision="approved", by=by, comment=comment, waivers=waivers,
                 fingerprint=fingerprint(brief, gate_id), date=(today or _now)())
    log.decisions.append(d)
    return d


def request_changes(brief: DesignBrief, log: DecisionLog, gate_id: str, by: str, comment: str) -> Decision:
    if not comment:
        raise ValueError("say what has to change")
    d = Decision(gate=gate_id, decision="changes_requested", by=by, comment=comment,
                 fingerprint=fingerprint(brief, gate_id), date=_now())
    log.decisions.append(d)
    return d


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()
