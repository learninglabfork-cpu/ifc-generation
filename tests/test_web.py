import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from ifcgen.web.app import create_app  # noqa: E402

SMALL = {"requirements": {"gfa_min": 300, "gfa_max": 700, "max_height": 12},
         "footprint": [[0, 0], [12, 0], [12, 10], [0, 10]], "storeys": {"count": 3, "height": 3.5}}


@pytest.fixture()
def env(tmp_path):
    app = create_app(tmp_path)
    c = TestClient(app)
    portal = app.state.portal
    ids = {n: portal.create_user(n, f"{n.lower()}@example.org", org) for n, org in [
        ("Rep", "Client"), ("Contrib", "Client"), ("Designer", "Studio"), ("IM", "BIM"), ("Reviewer", "BIM")]}

    def call(method, path, user, json=None):
        return c.request(method, path, json=json, headers={"X-User-Id": str(ids[user])})

    r = call("POST", "/api/projects", "Contrib", {
        "name": "Test Block", "brief": SMALL,
        "members": [[ids["Rep"], "CUSTOMER_REP"], [ids["Contrib"], "CUSTOMER_CONTRIBUTOR"],
                    [ids["Designer"], "DESIGN_LEAD"], [ids["IM"], "INFO_MANAGER"], [ids["Reviewer"], "REVIEWER"]]})
    assert r.status_code == 200, r.text
    return call, r.json()["project"]["id"], ids


def test_writes_require_an_acting_user(tmp_path):
    c = TestClient(create_app(tmp_path))
    assert c.post("/api/projects/1/gates/G0/checks").status_code == 401


def test_role_permissions_are_enforced(env):
    call, pid, _ = env
    call("POST", f"/api/projects/{pid}/gates/G0/checks", "Contrib")
    r = call("POST", f"/api/projects/{pid}/gates/G0/decision", "Contrib", {"decision": "approved"})
    assert r.status_code == 403 and "CUSTOMER_REP" in r.json()["detail"]
    brief = call("GET", f"/api/projects/{pid}", "Rep").json()["brief"]
    r = call("PUT", f"/api/projects/{pid}/brief", "Designer", {"brief": {**brief, "requirements": {"max_height": 30}}})
    assert r.status_code == 403  # design lead cannot move the customer's targets
    r = call("PUT", f"/api/projects/{pid}/brief", "Contrib", {"brief": {**brief, "envelope": {"wall_thickness": 0.5}}})
    assert r.status_code == 403  # customer contributor cannot change the build-up
    audit = call("GET", f"/api/projects/{pid}/audit", "Rep").json()
    assert sum(a["action"].startswith("denied.") for a in audit) == 3


def test_approval_needs_current_checks_and_four_eyes(env):
    call, pid, _ = env
    r = call("POST", f"/api/projects/{pid}/gates/G0/decision", "Rep", {"decision": "approved"})
    assert r.status_code == 409 and "run the G0 checks" in r.json()["detail"]
    call("POST", f"/api/projects/{pid}/gates/G0/checks", "Reviewer")
    assert call("POST", f"/api/projects/{pid}/gates/G0/decision", "Rep", {"decision": "approved"}).status_code == 200
    # The representative edits a G0 input, so they may not approve it again themselves.
    brief = call("GET", f"/api/projects/{pid}", "Rep").json()["brief"]
    brief["requirements"]["max_height"] = 15
    assert call("PUT", f"/api/projects/{pid}/brief", "Rep", {"brief": brief}).status_code == 200
    st = call("GET", f"/api/projects/{pid}", "Rep").json()
    assert [g["state"] for g in st["gates"]][0] == "stale"
    call("POST", f"/api/projects/{pid}/gates/G0/checks", "Reviewer")
    r = call("POST", f"/api/projects/{pid}/gates/G0/decision", "Rep", {"decision": "approved"})
    assert r.status_code == 403 and "four-eyes" in r.json()["detail"]


def test_full_flow_issue_and_view_model(env):
    call, pid, _ = env
    for gate in ("G0", "G1"):
        assert call("POST", f"/api/projects/{pid}/gates/{gate}/checks", "Designer").status_code == 200
        r = call("POST", f"/api/projects/{pid}/gates/{gate}/decision", "Rep", {"decision": "approved", "comment": "ok"})
        assert r.status_code == 200, r.text
    assert call("POST", f"/api/projects/{pid}/issues", "Designer", {"stage": "feasibility"}).status_code == 403
    assert call("POST", f"/api/projects/{pid}/issues", "IM", {"stage": "concept"}).status_code == 409
    r = call("POST", f"/api/projects/{pid}/issues", "IM", {"stage": "feasibility"})
    assert r.status_code == 200 and r.json()["revision"] == "P01"

    mesh = call("GET", f"/api/projects/{pid}/issues/P01/mesh", "Rep").json()
    assert mesh["delivery"]["Status"] == "ISSUED"
    assert {e["cls"] for e in mesh["elements"]} == {"IfcSpace"}
    review = call("GET", f"/api/projects/{pid}/gates/G1", "Rep").json()
    assert review["gate"]["state"] == "approved"
    assert any(x["label"] == "Gross floor area (GFA)" for x in review["results"])
    run_id = review["run"]["id"]
    guid = call("GET", f"/api/projects/{pid}/runs/{run_id}/mesh", "Rep").json()["elements"][0]["guid"]
    props = call("GET", f"/api/projects/{pid}/runs/{run_id}/elements/{guid}", "Rep").json()
    assert "Qto_SpaceBaseQuantities" in props["psets"]
    assert call("GET", f"/api/projects/{pid}/issues/P01/model.ifc", "Rep").content.startswith(b"ISO-10303-21")


def test_waiver_and_change_request(env):
    call, pid, _ = env
    call("POST", f"/api/projects/{pid}/gates/G0/checks", "Reviewer")
    call("POST", f"/api/projects/{pid}/gates/G0/decision", "Rep", {"decision": "approved"})
    brief = call("GET", f"/api/projects/{pid}", "Rep").json()["brief"]
    brief["storeys"] = {"count": 4, "height": 3.5}  # 14 m > 12 m limit
    call("PUT", f"/api/projects/{pid}/brief", "Designer", {"brief": brief, "note": "extra floor"})
    call("POST", f"/api/projects/{pid}/gates/G1/checks", "Designer")
    r = call("POST", f"/api/projects/{pid}/gates/G1/decision", "Rep", {"decision": "approved"})
    assert r.status_code == 409 and "req.height" in r.json()["detail"]
    r = call("POST", f"/api/projects/{pid}/gates/G1/decision", "Reviewer", {"decision": "changes_requested", "comment": "drop a floor"})
    assert r.status_code == 200 and r.json()["gate"]["state"] == "changes_requested"
    r = call("POST", f"/api/projects/{pid}/gates/G1/decision", "Rep",
             {"decision": "approved", "waivers": ["req.height"], "comment": "planning relaxation granted"})
    assert r.status_code == 200, r.text
    assert r.json()["gate"]["state"] == "approved"


def test_incomplete_brief_is_saved_but_cannot_be_checked(env):
    call, pid, _ = env
    brief = call("GET", f"/api/projects/{pid}", "Rep").json()["brief"]
    del brief["footprint"]
    r = call("PUT", f"/api/projects/{pid}/brief", "Designer", {"brief": brief})
    assert r.status_code == 200 and r.json()["saved"]["errors"]
    assert not r.json()["status"]["brief_valid"]
    r = call("POST", f"/api/projects/{pid}/gates/G1/checks", "Designer")
    assert r.status_code == 422 and r.json()["errors"][0]["loc"] == "footprint"


def test_ui_is_served(env):
    call, _, _ = env
    r = call("GET", "/", "Rep")
    assert r.status_code == 200 and "Brief to IFC" in r.text
    assert call("GET", "/static/vendor/three.module.min.js", "Rep").status_code == 200
