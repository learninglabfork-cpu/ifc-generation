"""Check an IFC deliverable against its stage's IDS (the acceptance contract)."""

from __future__ import annotations

from pathlib import Path

import ifcopenshell
import ifcopenshell.validate
from ifctester import ids, reporter

from .inputs import Stage

IDS_DIR = Path(__file__).resolve().parents[2] / "specs" / "ids"


def ids_path(stage: Stage) -> Path:
    return IDS_DIR / f"{stage.level}-{stage.value}.ids"


def check_schema(model: ifcopenshell.file) -> list[str]:
    """IFC schema + EXPRESS where-rule validation. Returns a list of issues (empty = valid)."""
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(model, log, express_rules=True)
    return [str(s.get("message", s)) for s in log.statements]


def check_ids(model: ifcopenshell.file, stage: Stage, ids_file: Path | None = None) -> dict:
    spec = ids.open(str(ids_file or ids_path(stage)), validate=True)
    spec.validate(model)
    report = reporter.Json(spec)
    report.report()
    return report.results


def summarise(results: dict) -> tuple[bool, list[str]]:
    lines, ok = [], True
    for s in results["specifications"]:
        status = "PASS" if s["status"] else "FAIL"
        ok &= bool(s["status"])
        lines.append(f"[{status}] {s['name']} ({s['total_checks_pass']}/{s['total_checks']} checks)")
    return ok, lines
