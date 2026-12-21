"""Run the automatic checks for each gate and write the customer review package."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import ifcopenshell
from shapely.geometry import Polygon

from .generator import DeliveryStatus, GenerationReport, generate, inner_outline
from .inputs import DesignBrief, Stage
from .process import (
    GATES, Check, DecisionLog, Gate, ProcessStatus, brief_hash, completeness_checks, evaluate, gates_required_to_issue, gates_up_to,
    model_checks, requirement_checks,
)
from .validate import check_ids, check_schema, summarise


@dataclass
class GateRun:
    gate: Gate
    model: ifcopenshell.file
    report: GenerationReport
    ids_ok: bool
    ids_lines: list[str]
    schema_issues: list[str]


def run_checks(brief: DesignBrief, upto_gate: str = "G3") -> tuple[list[Check], dict[str, GateRun]]:
    """Generate the draft model each gate reviews and run every automatic check on it."""
    checks = completeness_checks(brief)
    runs: dict[str, GateRun] = {}
    cache: dict[Stage, GateRun] = {}
    wwr = None
    for gate in gates_up_to(upto_gate):
        stage = gate.review_stage
        if stage not in cache:
            draft = brief.model_copy(update={"stage": stage})
            model, rep = generate(draft)
            ids_ok, lines = summarise(check_ids(model, stage))
            cache[stage] = GateRun(gate, model, rep, ids_ok, lines, check_schema(model))
        run = cache[stage]
        runs[gate.id] = run
        checks += model_checks(gate, run.schema_issues, run.ids_ok, run.ids_lines)
        if stage is Stage.DEVELOPED:
            wwr = run.report.achieved_wwr
    checks += requirement_checks(brief, wwr)
    keep = {g.id for g in gates_up_to(upto_gate)}
    return [c for c in checks if c.gate in keep], runs


# --------------------------------------------------------------------------- review package


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:g}"
    if isinstance(v, list) and v and isinstance(v[0], (list, tuple)):
        return f"{len(v)} vertices: " + ", ".join(f"({x:g}, {y:g})" for x, y in v)
    if isinstance(v, dict):
        set_items = {k: x for k, x in v.items() if x is not None}
        return ", ".join(f"{k}={_fmt(x)}" for k, x in set_items.items()) or "none"
    return "none" if v is None else str(v)


MATURITY_LABEL = {
    "assumed": "⚠ system default: confirm or change",
    "provided": "entered, awaiting your confirmation",
    "confirmed": "✔ confirmed",
}


def key_results(brief: DesignBrief, gate: Gate, report: GenerationReport) -> list[tuple[str, str]]:
    fp = Polygon(brief.footprint)
    rows = [
        ("Footprint area", f"{fp.area:,.1f} m²"),
        ("Gross floor area (GFA)", f"{brief.gross_floor_area:,.1f} m²"),
        ("Storeys × floor-to-floor", f"{brief.storeys.count} × {brief.storeys.height:g} m"),
        ("Building height", f"{brief.building_height:.2f} m"),
    ]
    if gate.review_stage.includes(Stage.CONCEPT):
        net = Polygon(inner_outline(brief.footprint, brief.envelope.wall_thickness)).area
        rows += [
            ("Net floor area per storey (inside external walls)", f"{net:,.1f} m² ({net / fp.area:.1%} of gross)"),
            ("Clear height (floor to underside of slab)", f"{brief.storeys.height - brief.envelope.slab_thickness:.2f} m"),
            ("External walls / slabs", f"{report.walls} / {report.slabs}"),
        ]
    if gate.review_stage.includes(Stage.DEVELOPED):
        rows += [
            ("Windows", f"{report.windows} × {brief.envelope.window_width:g} m × {brief.window_height:.2f} m"),
            ("Window-to-wall ratio: target → achieved",
             f"{brief.envelope.window_to_wall_ratio:.2f} → {report.achieved_wwr:.3f}"),
        ]
    return rows


def review_package(brief: DesignBrief, log: DecisionLog, gate_id: str, checks: list[Check],
                   runs: dict[str, GateRun], brief_name: str, draft_file: Optional[str] = None) -> str:
    status: ProcessStatus = evaluate(brief, log, checks)
    gs = status.gate(gate_id)
    gate = gs.gate
    run = runs[gate_id]
    m = status.maturity(gate_id)
    total = sum(m.values()) or 1
    L: list[str] = []
    w = L.append

    w(f"# Review package: {gate.id} {gate.title}")
    w("")
    w(f"**Project:** {brief.project.name} · **Brief:** `{brief_name}` (hash `{brief_hash(brief)}`) · "
      f"**Gate status:** {gs.state}")
    if draft_file:
        w(f"**Draft model:** `{draft_file}` (stage *{gate.review_stage.value}*, marked DRAFT)")
    w("")
    w("## The decision we need from you")
    w("")
    w(f"> **{gate.owner_question}**")
    w("")
    blockers = gs.blockers if gs.state != "approved" else []
    if blockers:
        w("Before you can approve, the following must be resolved:")
        w("")
        for c in blockers:
            hint = " You may accept this deviation (waiver, with a reason)." if c.waivable else " This must be fixed in the brief or the rules."
            w(f"- **{c.description}**: {c.detail}.{hint}")
        w("")
    w("Your options:")
    w("")
    w(f"1. **Approve**: the values below are frozen. Changing any of them later re-opens {gate.id} and every later gate.")
    if any(c.waivable and not c.passed for c in gs.checks):
        waive = " ".join(f"--waive {c.id}" for c in gs.checks if c.waivable and not c.passed)
        w(f"2. **Approve with waiver**: accept a missed target, with a reason (`{waive}`).")
    w(f"{'3' if any(c.waivable and not c.passed for c in gs.checks) else '2'}. **Request changes**: say what must change. The brief is updated, and this package is regenerated.")
    w("")

    w("## Inputs you are confirming")
    w("")
    w("| Input | Value | Status |")
    w("|---|---|---|")
    for f in status.fields:
        if f.gate == gate.id:
            w(f"| `{f.path}` | {_fmt(f.value)} | {MATURITY_LABEL[f.maturity]} |")
    w("")
    assumed = [f.path for f in status.fields if f.gate == gate.id and f.maturity == "assumed"]
    if assumed:
        w(f"*{len(assumed)} value(s) are system defaults. Approving them means you accept them as design decisions.*")
        w("")

    w("## What these inputs produce")
    w("")
    w("| Result | Value |")
    w("|---|---|")
    for k, v in key_results(brief, gate, run.report):
        w(f"| {k} | {v} |")
    w("")

    w("## Automatic checks (already run, no action unless failed)")
    w("")
    w("| Check | Result | Detail | Type |")
    w("|---|---|---|---|")
    for c in gs.checks:
        res = "✔ pass" if c.passed else ("✖ FAIL" if c.blocking else "△ warning")
        kind = "your target (waivable)" if c.waivable else (("completeness" if c.id.startswith("input.") else "technical") + ", blocking" if c.blocking else "advisory")
        if gs.decision and c.id in gs.decision.waivers and gs.state == "approved":
            res += " (waived)"
        w(f"| {c.description} | {res} | {c.detail} | {kind} |")
    w("")

    w("## Where this gate sits")
    w("")
    w("| Gate | Status | Approved by | Unlocks issue of |")
    w("|---|---|---|---|")
    for g in status.gates:
        by = f"{g.decision.by}, {g.decision.date[:10]}" if g.decision and g.decision.decision == "approved" else "–"
        marker = " ◀ this review" if g.gate.id == gate.id else ""
        w(f"| {g.gate.id} {g.gate.title}{marker} | {g.state} | {by} | {g.gate.unlocks.value if g.gate.unlocks else '–'} |")
    w("")
    w(f"**Data maturity up to {gate.id}:** {m['confirmed']}/{total} confirmed · {m['provided']} entered · "
      f"{m['assumed']} system defaults")
    w("")
    return "\n".join(L)


def delivery_status(brief: DesignBrief, status: ProcessStatus, stage: Stage, issued: bool = False,
                    revision: str = "") -> DeliveryStatus:
    """Maturity stamp for the file; only inputs that matter at ``stage`` are listed as assumed."""
    relevant = {g.id for g in gates_required_to_issue(stage)}
    return DeliveryStatus(
        status="ISSUED" if issued else "DRAFT",
        revision=revision,
        brief_hash=brief_hash(brief),
        gates_approved=" ".join(g.gate.id for g in status.gates if g.state == "approved"),
        assumed_inputs=" ".join(f.path for f in status.fields if f.maturity == "assumed" and f.gate in relevant),
    )


__all__ = ["run_checks", "review_package", "delivery_status", "key_results", "GATES"]
