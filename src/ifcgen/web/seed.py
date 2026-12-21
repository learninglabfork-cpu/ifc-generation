"""Sample data: fictional organisations, people and four projects at different points of the lifecycle.

Every step goes through :class:`Portal`, so the sample data exercises the real rules
(permissions, four-eyes, approve-what-you-reviewed, stale approvals) and the audit log
shows refused attempts as well as decisions.

    python -m ifcgen.web.seed --data data --reset
"""

from __future__ import annotations

import argparse
import datetime as dt
import shutil
from pathlib import Path

from . import db as dbm
from .service import Portal, PortalError

PEOPLE = [
    # name, email, organisation
    ("Maya Okafor", "maya.okafor@harbourline.example", "Harbourline Developments"),
    ("Tom Reyes", "tom.reyes@harbourline.example", "Harbourline Developments"),
    ("Grace Lin", "grace.lin@northgate-trust.example", "Northgate Schools Trust"),
    ("Omar Haddad", "omar.haddad@northgate-trust.example", "Northgate Schools Trust"),
    ("Lena Fischer", "lena.fischer@atelier-nine.example", "Atelier Nine Architects"),
    ("Sam Patel", "sam.patel@atelier-nine.example", "Atelier Nine Architects"),
    ("Priya Nair", "priya.nair@calder-bim.example", "Calder BIM Services"),
    ("Jonas Berg", "jonas.berg@calder-bim.example", "Calder BIM Services"),
    ("Eve Martin", "eve.martin@harbourline.example", "Harbourline Developments"),
]


class Clock:
    """Deterministic clock so the sample timeline reads like a real project."""

    def __init__(self, start: dt.datetime):
        self.t = start

    def __call__(self) -> str:
        return self.t.isoformat()

    def advance(self, **kw):
        self.t += dt.timedelta(**kw)


def seed(data_dir: str | Path, reset: bool = False, verbose: bool = True) -> Portal:
    data = Path(data_dir)
    if reset and data.exists():
        shutil.rmtree(data)
    conn = dbm.connect(data / "ifcgen.sqlite3")
    dbm.init(conn)
    clock = Clock(dt.datetime(2026, 9, 1, 9, 0, tzinfo=dt.timezone.utc))
    p = Portal(conn, data, clock=clock)
    say = print if verbose else (lambda *a, **k: None)

    u = {name.split()[0]: p.create_user(name, email, org) for name, email, org in PEOPLE}

    def step(label, fn, *args, expect_refusal=False, **kw):
        clock.advance(hours=3)
        try:
            out = fn(*args, **kw)
            say(f"  ok      {label}")
            if expect_refusal:
                raise AssertionError(f"expected refusal: {label}")
            return out
        except PortalError as e:
            if not expect_refusal:
                raise
            say(f"  refused {label}: {e}")

    def edit(pid, who, note, **changes):
        cur = p.status(pid)["brief"]
        new = {**cur}
        for k, v in changes.items():
            if isinstance(v, dict):
                new[k] = {**new.get(k, {}), **v}
            else:
                new[k] = v
        return p.save_brief(pid, u[who], new, note)

    # ------------------------------------------------------------------ 1. Riverside Office: full journey
    say("Riverside Office")
    pid = p.create_project(
        "Riverside Office", u["Tom"],
        [(u["Maya"], "CUSTOMER_REP"), (u["Tom"], "CUSTOMER_CONTRIBUTOR"), (u["Lena"], "DESIGN_LEAD"),
         (u["Priya"], "INFO_MANAGER"), (u["Jonas"], "REVIEWER"), (u["Eve"], "OBSERVER")],
        {"project": {"site_name": "Riverside Plot 7", "building_name": "Block A", "occupancy": "office"},
         "location": {"latitude": 51.5072, "longitude": -0.1276, "elevation": 11},
         "requirements": {"gfa_min": 4000, "gfa_max": 4500, "max_height": 20, "wwr_min": 0.3, "wwr_max": 0.45},
         "footprint": [[0, 0], [40, 0], [40, 18], [0, 18]], "storeys": {"count": 6, "height": 3.6}},
        description="Six-storey speculative office on the river frontage.",
    )
    step("Tom runs G0 checks", p.run_gate_checks, pid, "G0", u["Tom"])
    step("Tom tries to approve G0 (contributor)", p.decide, pid, "G0", u["Tom"], "approved", expect_refusal=True)
    step("Maya approves G0", p.decide, pid, "G0", u["Maya"], "approved", "Targets agreed with planning consultant")
    step("Lena runs G1 checks", p.run_gate_checks, pid, "G1", u["Lena"])
    step("Maya approves G1 with height breach", p.decide, pid, "G1", u["Maya"], "approved", expect_refusal=True)
    step("Maya requests changes at G1", p.decide, pid, "G1", u["Maya"], "changes_requested",
         "21.6 m breaks the 20 m planning limit. Keep six storeys, reduce floor-to-floor.")
    step("Lena reduces storey height", edit, pid, "Lena", "Floor-to-floor 3.6 → 3.3 m to meet height limit",
         storeys={"count": 6, "height": 3.3})
    step("Maya approves without re-running checks", p.decide, pid, "G1", u["Maya"], "approved", expect_refusal=True)
    step("Jonas runs G1 checks", p.run_gate_checks, pid, "G1", u["Jonas"])
    step("Maya approves G1", p.decide, pid, "G1", u["Maya"], "approved", "19.8 m, 4,320 m² GFA")
    step("Lena tries to issue feasibility", p.issue, pid, "feasibility", u["Lena"], expect_refusal=True)
    step("Priya issues feasibility", p.issue, pid, "feasibility", u["Priya"])
    step("Lena sets envelope build-up", edit, pid, "Lena", "Precast sandwich panel wall 350 mm",
         envelope={"wall_thickness": 0.35, "slab_thickness": 0.3})
    step("Tom tries to change wall thickness", edit, pid, "Tom", "", envelope={"wall_thickness": 0.25},
         expect_refusal=True)
    step("Lena runs G2 checks", p.run_gate_checks, pid, "G2", u["Lena"])
    step("Jonas comments", p.add_comment, pid, "G2", u["Jonas"],
         "Net-to-gross 95.6 % is reasonable for a plate this size. Clear height 3.0 m OK for raised floor.")
    step("Maya approves G2", p.decide, pid, "G2", u["Maya"], "approved")
    step("Priya issues concept", p.issue, pid, "concept", u["Priya"])
    step("Lena sets facade", edit, pid, "Lena", "40 % glazing, 1.5 m modules, precast concrete",
         envelope={"window_to_wall_ratio": 0.4, "wall_material": "Precast Concrete"})
    step("Lena runs G3 checks", p.run_gate_checks, pid, "G3", u["Lena"])
    step("Maya approves G3", p.decide, pid, "G3", u["Maya"], "approved", "Achieved WWR within range")
    step("Priya issues developed", p.issue, pid, "developed", u["Priya"])

    # ------------------------------------------------------------------ 2. Canal Street: waiver, waiting at G2
    clock.advance(days=4)
    say("Canal Street Residences")
    pid = p.create_project(
        "Canal Street Residences", u["Tom"],
        [(u["Maya"], "CUSTOMER_REP"), (u["Tom"], "CUSTOMER_CONTRIBUTOR"), (u["Sam"], "DESIGN_LEAD"),
         (u["Priya"], "INFO_MANAGER"), (u["Jonas"], "REVIEWER")],
        {"project": {"site_name": "Canal Street", "building_name": "Residential Block", "occupancy": "residential"},
         "requirements": {"gfa_min": 5600, "gfa_max": 6400, "max_height": 26},
         "footprint": [[0, 0], [36, 0], [36, 14], [14, 14], [14, 30], [0, 30]], "storeys": {"count": 7, "height": 3.15}},
        description="Seven-storey L-shaped residential block.",
    )
    step("Tom runs G0 checks", p.run_gate_checks, pid, "G0", u["Tom"])
    step("Maya approves G0", p.decide, pid, "G0", u["Maya"], "approved")
    step("Sam runs G1 checks", p.run_gate_checks, pid, "G1", u["Sam"])
    step("Maya waives GFA without a reason", p.decide, pid, "G1", u["Maya"], "approved", waivers=["req.gfa"],
         expect_refusal=True)
    step("Maya approves G1 with GFA waiver", p.decide, pid, "G1", u["Maya"], "approved",
         "GFA 5,096 m² is below target, accepted: the site boundary cannot move. Unit mix to be revisited.",
         waivers=["req.gfa"])
    step("Priya issues feasibility", p.issue, pid, "feasibility", u["Priya"])
    step("Sam sets envelope", edit, pid, "Sam", "Masonry cavity wall 400 mm", envelope={"wall_thickness": 0.4})
    step("Sam runs G2 checks", p.run_gate_checks, pid, "G2", u["Sam"])
    step("Jonas comments", p.add_comment, pid, "G2", u["Jonas"],
         "Clear height 2.90 m at 3.15 m floor-to-floor leaves little room for services. Customer to confirm.")

    # ------------------------------------------------------------------ 3. Northgate School: change after approval
    clock.advance(days=5)
    say("Northgate Primary School")
    pid = p.create_project(
        "Northgate Primary School", u["Omar"],
        [(u["Grace"], "CUSTOMER_REP"), (u["Omar"], "CUSTOMER_CONTRIBUTOR"), (u["Omar"], "CUSTOMER_REP"),
         (u["Lena"], "DESIGN_LEAD"),
         (u["Priya"], "INFO_MANAGER"), (u["Jonas"], "REVIEWER")],
        {"project": {"site_name": "Northgate Campus", "building_name": "Teaching Block", "occupancy": "education"},
         "requirements": {"gfa_min": 2200, "gfa_max": 2800, "max_height": 10},
         "footprint": [[0, 0], [48, 0], [48, 24], [0, 24]], "storeys": {"count": 2, "height": 4.0}},
        description="Two-storey teaching block.",
    )
    step("Omar runs G0 checks", p.run_gate_checks, pid, "G0", u["Omar"])
    step("Grace approves G0", p.decide, pid, "G0", u["Grace"], "approved")
    step("Lena runs G1 checks", p.run_gate_checks, pid, "G1", u["Lena"])
    step("Grace approves G1", p.decide, pid, "G1", u["Grace"], "approved")
    step("Priya issues feasibility", p.issue, pid, "feasibility", u["Priya"])
    step("Lena runs G2 checks", p.run_gate_checks, pid, "G2", u["Lena"])
    step("Grace approves G2 with default build-ups", p.decide, pid, "G2", u["Grace"], "approved",
         "Default 300 mm wall and 250 mm slab accepted for concept")
    step("Priya issues concept", p.issue, pid, "concept", u["Priya"])
    step("Omar extends the footprint", edit, pid, "Omar", "Trust added a two-classroom wing (+8 m)",
         footprint=[[0, 0], [56, 0], [56, 24], [0, 24]])
    step("Grace re-approves G1 without new checks", p.decide, pid, "G1", u["Grace"], "approved", expect_refusal=True)
    step("Jonas runs G1 checks on the extended footprint", p.run_gate_checks, pid, "G1", u["Jonas"])
    step("Omar approves his own footprint change (four-eyes)", p.decide, pid, "G1", u["Omar"], "approved",
         expect_refusal=True)
    # G1 now waits for Grace: 2,688 m² is inside the 2,200-2,800 m² target, so she can approve it.

    # ------------------------------------------------------------------ 4. Depot: brief started, massing missing
    clock.advance(days=2)
    say("Eastside Logistics Depot")
    p.create_project(
        "Eastside Logistics Depot", u["Tom"],
        [(u["Maya"], "CUSTOMER_REP"), (u["Tom"], "CUSTOMER_CONTRIBUTOR"), (u["Sam"], "DESIGN_LEAD"),
         (u["Priya"], "INFO_MANAGER")],
        {"project": {"site_name": "Eastside Industrial Estate", "occupancy": "logistics"},
         "requirements": {"gfa_min": 9000, "max_height": 15}},
        description="Single-storey warehouse; massing not yet proposed.",
    )
    return p


def main() -> None:
    ap = argparse.ArgumentParser(description="Load sample data into the portal database")
    ap.add_argument("--data", default="data")
    ap.add_argument("--reset", action="store_true", help="delete the data folder first")
    a = ap.parse_args()
    seed(a.data, reset=a.reset)
    print(f"sample data written to {Path(a.data).resolve()}")


if __name__ == "__main__":
    main()
