import json

import pytest

import ifcopenshell
import ifcopenshell.util.element as E
from ifcgen import DesignBrief, Stage
from ifcgen.cli import main
from ifcgen.process import DecisionLog, approve, evaluate, fingerprint, is_provided, request_changes
from ifcgen.review import review_package, run_checks

BASE = {
    "project": {"name": "Gate Test"},
    "requirements": {"gfa_min": 500, "gfa_max": 700, "max_height": 12},
    "footprint": [[0, 0], [20, 0], [20, 10], [0, 10]],
    "storeys": {"count": 3, "height": 3.5},
}


def brief(**overrides) -> DesignBrief:
    data = json.loads(json.dumps(BASE))
    for k, v in overrides.items():
        data[k] = v
    return DesignBrief.model_validate(data)


def approve_through(b: DesignBrief, log: DecisionLog, last: str):
    for g in ["G0", "G1", "G2", "G3"]:
        checks, _ = run_checks(b, g)
        approve(b, log, g, "Client", checks)
        if g == last:
            return


# ----------------------------------------------------------------- provenance


def test_provenance_distinguishes_entered_from_default():
    b = brief(envelope={"wall_thickness": 0.4})
    assert is_provided(b, "footprint")
    assert is_provided(b, "envelope.wall_thickness")
    assert not is_provided(b, "envelope.slab_thickness")
    assert not is_provided(b, "location")
    st = evaluate(b, DecisionLog())
    by_path = {f.path: f.maturity for f in st.fields}
    assert by_path["envelope.wall_thickness"] == "provided"
    assert by_path["envelope.slab_thickness"] == "assumed"


def test_approval_raises_maturity_to_confirmed():
    b, log = brief(), DecisionLog()
    approve_through(b, log, "G2")
    m = evaluate(b, log).maturity("G2")
    assert m["confirmed"] == sum(m.values())  # approving accepts defaults as decisions


# ----------------------------------------------------------------- gate ordering and blocking


def test_gates_must_be_approved_in_order():
    b, log = brief(), DecisionLog()
    checks, _ = run_checks(b, "G1")
    with pytest.raises(PermissionError, match="G0"):
        approve(b, log, "G1", "Client", checks)


def test_customer_target_blocks_until_fixed_or_waived():
    b, log = brief(storeys={"count": 4, "height": 3.5}), DecisionLog()  # 14 m > 12 m, GFA 800 > 700
    approve_through(b, log, "G0")
    checks, _ = run_checks(b, "G1")
    with pytest.raises(PermissionError, match="req.height"):
        approve(b, log, "G1", "Client", checks)
    with pytest.raises(PermissionError, match="comment"):
        approve(b, log, "G1", "Client", checks, waivers=["req.height", "req.gfa"])
    d = approve(b, log, "G1", "Client", checks, waivers=["req.height", "req.gfa"], comment="Planning relaxation agreed")
    assert d.waivers == ["req.height", "req.gfa"]
    assert evaluate(b, log, checks).gate("G1").state == "approved"


def test_technical_checks_cannot_be_waived():
    b, log = brief(), DecisionLog()
    approve_through(b, log, "G0")
    checks, _ = run_checks(b, "G1")
    with pytest.raises(PermissionError, match="cannot waive"):
        approve(b, log, "G1", "Client", checks, waivers=["ifc.ids.G1"], comment="x")


def test_missing_customer_only_input_blocks_g0():
    b = DesignBrief.model_validate({k: v for k, v in BASE.items()})
    checks, _ = run_checks(b, "G0")
    assert all(c.passed for c in checks if c.blocking)
    # Without requirements the gate still passes, but warns.
    b2 = DesignBrief.model_validate({k: v for k, v in BASE.items() if k != "requirements"})
    warn = [c for c in run_checks(b2, "G0")[0] if c.id == "input.requirements"]
    assert warn and not warn[0].passed and not warn[0].blocking


# ----------------------------------------------------------------- change control


def test_upstream_change_makes_all_later_approvals_stale():
    b, log = brief(), DecisionLog()
    approve_through(b, log, "G3")
    assert all(g.state == "approved" for g in evaluate(b, log).gates)
    changed = brief(storeys={"count": 3, "height": 3.6})
    states = {g.gate.id: g.state for g in evaluate(changed, log).gates}
    assert states == {"G0": "approved", "G1": "stale", "G2": "stale", "G3": "stale"}


def test_downstream_change_leaves_upstream_approved():
    b, log = brief(), DecisionLog()
    approve_through(b, log, "G3")
    changed = brief(envelope={"window_to_wall_ratio": 0.5})
    states = {g.gate.id: g.state for g in evaluate(changed, log).gates}
    assert states == {"G0": "approved", "G1": "approved", "G2": "approved", "G3": "stale"}


def test_changes_requested_reopens_gate():
    b, log = brief(), DecisionLog()
    approve_through(b, log, "G1")
    request_changes(b, log, "G1", "Client", "Need a deeper plan")
    st = evaluate(b, log)
    assert st.gate("G1").state == "changes_requested"
    assert st.gate("G2").state == "open"
    assert not st.can_issue(Stage.FEASIBILITY)[0]


def test_fingerprint_is_cumulative():
    a, b = brief(), brief(project={"name": "Gate Test", "occupancy": "residential"})
    assert fingerprint(a, "G1") != fingerprint(b, "G1")  # G0 field change reaches G1's fingerprint
    assert fingerprint(a, "G0") != fingerprint(b, "G0")


# ----------------------------------------------------------------- review package and CLI flow


def test_review_package_states_the_decision_and_flags_defaults():
    b, log = brief(), DecisionLog()
    approve_through(b, log, "G1")
    checks, runs = run_checks(b, "G2")
    md = review_package(b, log, "G2", checks, runs, "brief.json")
    assert "Are the wall and slab build-ups right?" in md
    assert "system default" in md
    assert "Net floor area per storey" in md


def test_cli_issue_requires_gates_and_stamps_file(tmp_path, capsys):
    path = tmp_path / "brief.json"
    path.write_text(json.dumps(BASE))
    out = tmp_path / "issued"
    assert main(["issue", str(path), "--stage", "feasibility", "-d", str(out)]) == 1
    for g in ["G0", "G1"]:
        assert main(["approve", str(path), "--gate", g, "--by", "Client"]) == 0
    assert main(["issue", str(path), "--stage", "feasibility", "-d", str(out)]) == 0
    assert main(["issue", str(path), "--stage", "concept", "-d", str(out)]) == 1
    model = ifcopenshell.open(str(out / "brief_feasibility_P01.ifc"))
    d = E.get_psets(model.by_type("IfcProject")[0])["ifcgen_Delivery"]
    assert d["Status"] == "ISSUED" and d["Revision"] == "P01" and d["GatesApproved"] == "G0 G1"
    assert d["AssumedInputs"] == "-"  # nothing relevant to feasibility is a default
    log = DecisionLog.load(path)
    assert [i.revision for i in log.issues] == ["P01"]
