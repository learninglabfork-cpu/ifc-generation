"""Command line: brief.json -> validated IFC + IDS report.

    ifcgen generate examples/office_developed.json -o out/office.ifc
    ifcgen check out/office.ifc --stage developed
    ifcgen schema > specs/design-brief.schema.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import ifcopenshell
from pydantic import ValidationError

from .generator import generate
from .inputs import DesignBrief, Stage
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
    model, report = generate(brief)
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

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
