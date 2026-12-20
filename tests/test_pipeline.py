import json
from pathlib import Path

import pytest
from pydantic import ValidationError

import ifcopenshell.util.element as E
from ifcgen import DesignBrief, Stage, generate
from ifcgen.generator import inner_outline
from ifcgen.validate import check_ids, check_schema, summarise

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"

MINIMAL = {"project": {"name": "Test"}, "footprint": [[0, 0], [20, 0], [20, 10], [0, 10]], "storeys": {"count": 3, "height": 3.5}}


def brief(**overrides) -> DesignBrief:
    return DesignBrief.model_validate({**MINIMAL, **overrides})


# ----------------------------------------------------------------- input validation


def test_minimum_input_is_three_fields():
    b = DesignBrief.model_validate(MINIMAL)
    assert b.stage is Stage.FEASIBILITY
    assert b.gross_floor_area == pytest.approx(600.0)


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"footprint": [[0, 0], [10, 10], [10, 0], [0, 10]]}, "simple polygon"),
        ({"footprint": [[0, 0], [0.5, 0], [0.5, 0.5]]}, "too small"),
        ({"footprint": [[0, 0], [5, 0], [10, 0], [10, 10], [0, 10]]}, "collinear"),
        ({"storeys": {"count": 0, "height": 3}}, "greater than or equal"),
        ({"envelope": {"wall_thickness": 1.5}, "footprint": [[0, 0], [2.5, 0], [2.5, 20], [0, 20]]}, "too large"),
        ({"unknown_field": 1}, "Extra inputs"),
    ],
)
def test_invalid_briefs_are_rejected(overrides, message):
    with pytest.raises(ValidationError, match=message):
        brief(**overrides)


def test_clockwise_footprint_is_normalised():
    b = brief(footprint=[[0, 0], [0, 10], [20, 10], [20, 0]])
    model, _ = generate(b.model_copy(update={"stage": Stage.CONCEPT}))
    # Walls must still be offset inward: every wall's inner face lies inside the footprint.
    assert all(0 <= x <= 20 and 0 <= y <= 10 for x, y in inner_outline(b.footprint, 0.3))


# ----------------------------------------------------------------- generation per stage


@pytest.mark.parametrize("schema", ["IFC4", "IFC4X3"])
@pytest.mark.parametrize("stage", list(Stage))
def test_each_stage_passes_schema_and_its_ids(stage, schema):
    model, report = generate(brief(stage=stage.value, ifc_schema=schema))
    assert check_schema(model) == []
    ok, lines = summarise(check_ids(model, stage))
    assert ok, "\n".join(lines)


def test_stage_content_is_cumulative():
    counts = {}
    for stage in Stage:
        model, _ = generate(brief(stage=stage.value))
        counts[stage] = {c: len(model.by_type(c)) for c in ("IfcSpace", "IfcWall", "IfcSlab", "IfcWindow")}
    assert counts[Stage.FEASIBILITY] == {"IfcSpace": 3, "IfcWall": 0, "IfcSlab": 0, "IfcWindow": 0}
    assert counts[Stage.CONCEPT]["IfcWall"] == 12 and counts[Stage.CONCEPT]["IfcSlab"] == 4
    assert counts[Stage.CONCEPT]["IfcWindow"] == 0
    assert counts[Stage.DEVELOPED]["IfcWindow"] > 0


def test_earlier_stage_model_fails_later_stage_ids():
    model, _ = generate(brief(stage="feasibility"))
    ok, _ = summarise(check_ids(model, Stage.DEVELOPED))
    assert not ok


def test_guids_are_deterministic_and_stable_across_stages():
    a, _ = generate(brief(stage="concept"))
    b, _ = generate(brief(stage="developed"))
    ids_a = {e.Name: e.GlobalId for e in a.by_type("IfcWall")}
    ids_b = {e.Name: e.GlobalId for e in b.by_type("IfcWall")}
    assert ids_a == ids_b
    assert len(set(ids_a.values())) == len(ids_a)


def test_quantities_match_brief():
    b = brief(stage="developed")
    model, report = generate(b)
    building = model.by_type("IfcBuilding")[0]
    q = E.get_psets(building)["Qto_BuildingBaseQuantities"]
    assert q["GrossFloorArea"] == pytest.approx(600.0)
    assert q["Height"] == pytest.approx(10.5)
    assert abs(report.achieved_wwr - b.envelope.window_to_wall_ratio) < 0.1


def test_zero_wwr_produces_no_windows_and_still_passes():
    model, report = generate(brief(stage="developed", envelope={"window_to_wall_ratio": 0}))
    assert report.windows == 0
    assert summarise(check_ids(model, Stage.DEVELOPED))[0]


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.json")), ids=lambda p: p.stem)
def test_examples(path):
    b = DesignBrief.model_validate(json.loads(path.read_text()))
    model, _ = generate(b)
    assert check_schema(model) == []
    assert summarise(check_ids(model, b.stage))[0]
