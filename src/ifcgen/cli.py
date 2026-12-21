"""Command line.

Drafting (any time, no approvals needed):
    ifcgen generate brief.json -o out/draft.ifc            brief -> DRAFT IFC + checks
    ifcgen check model.ifc --stage developed               any IFC vs a stage IDS
    ifcgen schema                                          JSON Schema of the brief

Quality-gated delivery (see docs/05-quality-gates.md):
    ifcgen status brief.json                               gates, maturity, what is blocking
    ifcgen review brief.json [--gate G1]                   customer review package + draft model
    ifcgen approve brief.json --gate G1 --by "Name" [--waive req.gfa --comment "..."]
    ifcgen request-changes brief.json --gate G1 --by "Name" --comment "..."
    ifcgen issue brief.json --stage feasibility            ISSUED IFC, only if its gates are current
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import ifcopenshell
from pydantic import ValidationError

from . import process
from .generator import generate
from .inputs import DesignBrief, Stage
from .review import delivery_status, review_package, run_checks
from .validate import check_ids, check_schema, summarise


def _load_brief(path: str, stage: str | None) -> DesignBrief:
    data = json.loads(Path(path).read_text())
    if stage:
        data["stage"] = stage
    return DesignBrief.model_validate(data)


def _report_checks(model, stage: Stage) -> bool:
    schema_issues = check_schema(model)
    print(f"[{'PASS' if not schema_issues else 'FAIL'}] IFC schema and EXPRESS rules ({len(schema_issues)} issues)")
    for issue in schema_issues[:20]:
        print("   -", issue)
    ok, lines = summarise(check_ids(model, stage))
    print("\n".join(lines))
    return ok and not schema_issues


def cmd_generate(args) -> int:
    try:
        brief = _load_brief(args.brief, args.stage)
    except ValidationError as e:
        print(f"Invalid design brief {args.brief}:\n{e}", file=sys.stderr)
        return 2
    log = process.DecisionLog.load(args.brief)
    model, report = generate(brief, delivery_status(brief, process.evaluate(brief, log), brief.stage))
    out = Path(args.output or Path(args.brief).with_suffix(".ifc").name)
    out.parent.mkdir(parents=True, exist_ok=True)
    model.write(str(out))
    print(f"wrote {out}")
    print(json.dumps(report.as_dict(), indent=2))
    if args.no_check:
        return 0
    return 0 if _report_checks(model, brief.stage) else 1


def cmd_check(args) -> int:
    return 0 if _report_checks(ifcopenshell.open(args.ifc), Stage(args.stage)) else 1


def _brief_or_exit(path: str) -> DesignBrief:
    try:
        return _load_brief(path, None)
    except ValidationError as e:
        print(f"Invalid design brief {path}:\n{e}", file=sys.stderr)
        raise SystemExit(2)


def cmd_status(args) -> int:
    brief = _brief_or_exit(args.brief)
    log = process.DecisionLog.load(args.brief)
    checks, _ = run_checks(brief)
    st = process.evaluate(brief, log, checks)
    print(f"{brief.project.name}  (brief hash {process.brief_hash(brief)})\n")
    for g in st.gates:
        d = g.decision
        who = f" by {d.by} {d.date[:10]}" if d else ""
        flag = f"  [{len(g.blockers)} blocking]" if g.blockers and g.state != "approved" else ""
        print(f"  {g.gate.id} {g.gate.title:<22} {g.state:<18}{who}{flag}")
    m = st.maturity()
    print(f"\nData maturity: {m['confirmed']} confirmed, {m['provided']} entered, {m['assumed']} system defaults")
    for stage in Stage:
        ok, why = st.can_issue(stage)
        print(f"  issue {stage.value:<12} {'ready' if ok else 'blocked: ' + '; '.join(why)}")
    for i in log.issues:
        print(f"  issued {i.revision} {i.stage} {i.date[:10]} -> {i.file}")
    nxt = st.next_gate()
    if nxt:
        print(f"\nNext: ifcgen review {args.brief} --gate {nxt.gate.id}")
    return 0


def cmd_review(args) -> int:
    brief = _brief_or_exit(args.brief)
    log = process.DecisionLog.load(args.brief)
    gate_id = args.gate
    if not gate_id:
        nxt = process.evaluate(brief, log).next_gate()
        gate_id = nxt.gate.id if nxt else process.GATES[-1].id
    checks, runs = run_checks(brief, gate_id)
    st = process.evaluate(brief, log, checks)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(args.brief).stem
    gate = process.GATE_BY_ID[gate_id]
    draft = out_dir / f"{stem}_{gate_id}_draft_{gate.review_stage.value}.ifc"
    model, _ = generate(brief.model_copy(update={"stage": gate.review_stage}), delivery_status(brief, st, gate.review_stage))
    model.write(str(draft))
    md = out_dir / f"{stem}_{gate_id}_review.md"
    md.write_text(review_package(brief, log, gate_id, checks, runs, args.brief, str(draft)))
    print(f"wrote {md}\nwrote {draft}")
    blockers = st.gate(gate_id).blockers
    print(f"{gate_id}: {st.gate(gate_id).state}, {len(blockers)} blocking check(s)")
    return 0


def cmd_approve(args) -> int:
    brief = _brief_or_exit(args.brief)
    log = process.DecisionLog.load(args.brief)
    checks, _ = run_checks(brief, args.gate)
    try:
        d = process.approve(brief, log, args.gate, args.by, checks, comment=args.comment or "", waivers=args.waive or [])
    except PermissionError as e:
        print(f"Not approved: {e}", file=sys.stderr)
        return 1
    path = log.save(args.brief)
    print(f"{d.gate} approved by {d.by} (fingerprint {d.fingerprint}) -> {path}")
    return 0


def cmd_request_changes(args) -> int:
    brief = _brief_or_exit(args.brief)
    log = process.DecisionLog.load(args.brief)
    d = process.request_changes(brief, log, args.gate, args.by, args.comment)
    print(f"{d.gate}: changes requested by {d.by} -> {log.save(args.brief)}")
    return 0


def cmd_issue(args) -> int:
    brief = _brief_or_exit(args.brief)
    stage = Stage(args.stage)
    log = process.DecisionLog.load(args.brief)
    last_gate = process.gates_required_to_issue(stage)[-1].id
    checks, _ = run_checks(brief, last_gate)
    st = process.evaluate(brief, log, checks)
    ok, why = st.can_issue(stage)
    if not ok:
        print("Cannot issue: " + "; ".join(why), file=sys.stderr)
        return 1
    rev = log.next_revision()
    issued = brief.model_copy(update={"stage": stage})
    model, _ = generate(issued, delivery_status(brief, st, stage, issued=True, revision=rev))
    if not _report_checks(model, stage):
        print("Cannot issue: generated model fails its checks", file=sys.stderr)
        return 1
    out = Path(args.output_dir) / f"{Path(args.brief).stem}_{stage.value}_{rev}.ifc"
    out.parent.mkdir(parents=True, exist_ok=True)
    model.write(str(out))
    log.issues.append(process.Issue(stage=stage.value, revision=rev, date=process._now(),
                                    brief_hash=process.brief_hash(brief), file=str(out)))
    log.save(args.brief)
    print(f"issued {rev}: {out}")
    return 0


def cmd_schema(_args) -> int:
    print(json.dumps(DesignBrief.model_json_schema(), indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ifcgen", description="Generate IFC deliverables directly from a design brief.")
    sub = p.add_subparsers(dest="command", required=True)

    g = sub.add_parser("generate", help="design brief JSON -> IFC, then check against the stage IDS")
    g.add_argument("brief")
    g.add_argument("-o", "--output")
    g.add_argument("--stage", choices=[s.value for s in Stage], help="override the stage in the brief")
    g.add_argument("--no-check", action="store_true", help="skip schema and IDS checks")
    g.set_defaults(func=cmd_generate)

    c = sub.add_parser("check", help="check any IFC file against a stage IDS")
    c.add_argument("ifc")
    c.add_argument("--stage", required=True, choices=[s.value for s in Stage])
    c.set_defaults(func=cmd_check)

    s = sub.add_parser("schema", help="print the JSON Schema of the design brief")
    s.set_defaults(func=cmd_schema)

    gate_ids = [g.id for g in process.GATES]
    st = sub.add_parser("status", help="gate status, data maturity and what blocks issue")
    st.add_argument("brief")
    st.set_defaults(func=cmd_status)

    r = sub.add_parser("review", help="write the customer review package and draft model for a gate")
    r.add_argument("brief")
    r.add_argument("--gate", choices=gate_ids, help="default: next gate that is not approved")
    r.add_argument("-d", "--output-dir", default="out/review")
    r.set_defaults(func=cmd_review)

    a = sub.add_parser("approve", help="record the customer's approval of a gate")
    a.add_argument("brief")
    a.add_argument("--gate", required=True, choices=gate_ids)
    a.add_argument("--by", required=True, help="name of the person deciding for the customer")
    a.add_argument("--comment")
    a.add_argument("--waive", action="append", help="accept a failing customer-target check (repeatable)")
    a.set_defaults(func=cmd_approve)

    rc = sub.add_parser("request-changes", help="record that the customer rejected a gate")
    rc.add_argument("brief")
    rc.add_argument("--gate", required=True, choices=gate_ids)
    rc.add_argument("--by", required=True)
    rc.add_argument("--comment", required=True)
    rc.set_defaults(func=cmd_request_changes)

    i = sub.add_parser("issue", help="issue a stage deliverable (needs current approvals)")
    i.add_argument("brief")
    i.add_argument("--stage", required=True, choices=[s.value for s in Stage])
    i.add_argument("-d", "--output-dir", default="out/issued")
    i.set_defaults(func=cmd_issue)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
