# 5. Quality-gated delivery: where the customer decides

Generating IFC directly removes manual modelling. It does **not** remove the customer's decisions, and it shouldn't. This process puts those decisions at the few points where they control data quality, and automates everything between them.

## Principle

> **The system does everything that can be checked. The customer decides everything that can only be judged.**

* **Automatic (no customer time):** input validity, geometry sanity, derivation, IFC schema and EXPRESS rules, IDS compliance, comparison of results with the customer's own targets.
* **Customer (at a gate):** "is this what I want?" Intent, trade-offs and accepting deviations. A machine cannot answer these, and a wrong answer gets more expensive the later it is found.

Quality rises in steps because each gate **freezes** one layer of data before the next layer is built on it:

```
 data quality ▲
              │                                              ┌──── G3 facade confirmed ──▶ issue DEVELOPED
              │                                ┌──── G2 envelope confirmed ──▶ issue CONCEPT
              │                  ┌──── G1 massing confirmed ──▶ issue FEASIBILITY
              │    ┌──── G0 requirements agreed
              │────┘  assumed → provided → confirmed
              └──────────────────────────────────────────────────────────────────────────▶ time
```

## The loop at every gate

```
            ┌──────────── Customer ────────────┐
            │ enters / changes the brief       │◀──────────────────────────────┐
            └───────────────┬──────────────────┘                               │
                            ▼                                                  │
 System  ── 1 validate input (fail fast) ── 2 generate DRAFT model ── 3 run checks   │
                            │                                                  │
                            ▼                                                  │
 System  ── 4 review package: question, inputs + their maturity, results, checks │
                            │                                                  │
                            ▼                                                  │
            ┌──────────── Customer decision ───────────────────────────────┐    │
            │  Approve  │  Approve with waiver (reason)  │  Request changes ├────┘
            └─────┬─────┴───────────────┬────────────────┴─────────────────┘
                  ▼                     ▼
 System  ── 5 record decision + fingerprint ── 6 ISSUE the stage (only if all its gates are current)
```

Drafts can be generated at any time and as often as needed. They are stamped `DRAFT` in the IFC header and in `ifcgen_Delivery.Status`. Only step 6 produces an `ISSUED` file, with a revision number (P01, P02…).

## Who owns which data

Each input is either something **only the customer can know**, something the **design team proposes and the customer confirms**, or something the **system derives**. The customer is only ever asked about the first two.

| Data | Owner | Can stay a default? | Confirmed at |
|---|---|---|---|
| Project identity (name, site, building, occupancy) | Customer | name: **no** | G0 |
| Acceptance targets (GFA range, height limit, WWR range) | Customer | yes, but warned: without targets the design can't be checked against intent | G0 |
| Geolocation, IFC schema | Customer / BIM manager | yes | G0 |
| Footprint, storey count, floor-to-floor height | Customer (or designer proposal) | **no** | G1 |
| Wall and slab thickness | Designer proposes | yes, if accepted at the gate | G2 |
| Window-to-wall ratio, window size, sill, materials | Designer proposes | yes, if accepted at the gate | G3 |
| Walls, slabs, spaces, openings, windows, quantities, GUIDs | System | n/a: derived | never asked |

### Data maturity

| Level | Meaning | How it is reached |
|---|---|---|
| **assumed** | System default; nobody has looked at it | Value not written in the brief |
| **provided** | Written in the brief, not yet confirmed | Customer or designer enters it |
| **confirmed** | Covered by a current customer approval | The gate that owns it is approved and its fingerprint still matches |

Approving a gate whose values are still defaults is allowed (except for "no default" inputs). The customer has seen them in the review package, so they become decisions, not accidents. Each IFC file records its own maturity in `IfcProject › ifcgen_Delivery` (`GatesApproved`, `AssumedInputs`, `BriefHash`), so a receiver can see exactly what was confirmed.

## The gates

### G0 – Requirements agreed (before any design work)

| | |
|---|---|
| **Question to the customer** | Is this the right project, and are these the targets the design will be judged against? |
| **Customer confirms** | project identity, occupancy, schema, location, **acceptance targets** |
| **Also agreed here (outside the tool)** | target stage, use cases, and the stage IDS files as the contractual information requirement (see [02](02-use-cases-by-stage.md)) |
| **Blocking checks** | project name entered |
| **Advisory** | no acceptance targets defined |
| **Why here** | Targets turn later reviews from opinion into measurement. Without them G1–G3 can only check form, not intent. |

### G1 – Massing approved → feasibility can be issued

| | |
|---|---|
| **Question** | Is this the building you want: outline, number of storeys, floor-to-floor height and resulting area? |
| **Customer confirms** | footprint, storey count, storey height (all mandatory, no defaults) |
| **Evidence shown** | footprint area, GFA, building height, draft feasibility IFC |
| **Blocking checks** | inputs entered · IFC schema · feasibility IDS · **GFA within target** · **height ≤ limit** (the last two waivable) |
| **Why here** | Massing drives everything downstream: area, cost, planning. Every later gate is built on it, so an error here costs the most if it is found late. |

### G2 – Envelope approved → concept can be issued

| | |
|---|---|
| **Question** | Are the wall and slab build-ups right? (They set net area and clear height.) |
| **Customer confirms** | wall thickness, slab thickness (defaults allowed, but shown as ⚠) |
| **Evidence shown** | net floor area per storey and net-to-gross %, clear height, wall and slab counts, draft concept IFC |
| **Blocking checks** | IFC schema · concept IDS |
| **Why here** | This is the first point where *net* (lettable or usable) area and clear height exist. These are what customers usually care about and rarely see until much later. |

### G3 – Facade approved → developed design can be issued

| | |
|---|---|
| **Question** | Is the glazing (amount, window size, sill) and the material choice right? |
| **Customer confirms** | target WWR, window width, sill height, wall and slab materials |
| **Evidence shown** | number and size of windows, target vs **achieved** WWR, draft developed IFC |
| **Blocking checks** | IFC schema · developed IDS · **achieved WWR within target** (waivable) |
| **Why here** | Facade drives energy performance, cost and appearance. Windows come in whole units, so the achieved WWR differs from the target, and the customer must see and accept the real number. |

### Decision options and their rules

| Decision | Allowed when | Recorded |
|---|---|---|
| **Approve** | all earlier gates approved *and current*; no failing blocking check | who, when, fingerprint |
| **Approve with waiver** | the only failures are the customer's **own targets**; a reason is mandatory | + waived check ids + reason |
| **Request changes** | always; a comment saying what must change is mandatory | who, when, comment; gate re-opens and later gates cannot proceed |

Technical checks (schema, IDS, mandatory inputs) **can never be waived**. A model that fails them is not a valid deliverable, whatever the customer accepts.

## Change control: approvals expire on their own

Each approval stores a fingerprint of the values it covers **plus all values approved at earlier gates**. When the brief changes, `ifcgen status` recomputes the fingerprints:

| Change after everything was approved | G0 | G1 | G2 | G3 | Can issue |
|---|---|---|---|---|---|
| Window-to-wall ratio 0.35 → 0.50 | ✔ | ✔ | ✔ | stale | feasibility, concept |
| Wall thickness 0.30 → 0.40 | ✔ | ✔ | stale | stale | feasibility |
| Footprint widened by 2 m | ✔ | stale | stale | stale | nothing |
| Occupancy office → residential | stale | stale | stale | stale | nothing |

Nobody needs to remember what an upstream change affects. The process does, and it asks for exactly the gates that are now out of date. Changes that only affect later gates leave earlier approvals and issues valid.

## Audit trail and ISO 19650 alignment

* `<brief>.decisions.json` sits next to the brief. It is an append-only log of every decision (including rejections) and every issue (stage, revision, brief hash, file). Commit it with the brief: together they are the full project record.
* Mapping to ISO 19650 container states: **draft** = Work in Progress, **review package at a gate** = Shared (for review and authorisation), **issued revision** = Published, **gate approval** = authorise and accept.

## What the customer never has to do

* model anything, or touch IFC
* check schema conformance, property sets or quantities: IDS does this
* remember what a change affects: fingerprints do this
* read a full model: the review package shows only the inputs they own and the results those inputs produce

## Commands

```bash
ifcgen status brief.json
```

```bash
ifcgen review brief.json --gate G1
```

```bash
ifcgen approve brief.json --gate G1 --by "A. Client"
```

```bash
ifcgen approve brief.json --gate G1 --by "A. Client" --waive req.height --comment "Planning relaxation granted"
```

```bash
ifcgen request-changes brief.json --gate G1 --by "A. Client" --comment "Keep 6 storeys under 20 m"
```

```bash
ifcgen issue brief.json --stage feasibility
```

`status` shows the gates, maturity and what blocks each issue. `review` writes a Markdown review package plus a draft IFC to `out/review/`. `approve` refuses to record an approval while a blocking check fails or an earlier gate is not current. `issue` writes `out/issued/<brief>_<stage>_P01.ifc` and records it in the decision log.

In production these commands sit behind a front-end (portal, form or e-mail approval link). The person approving is the customer's authorised decision-maker, and the CLI is the reference implementation of the rules.

## Worked example

`examples/riverside_gated.json`: 6 storeys × 3.6 m on a 40 × 18 m footprint, with a 20 m height limit and a GFA target of 4,000–4,500 m².

1. **G0** approved.
2. **G1** review: GFA 4,320 m² ✔, height 21.6 m ✖. Approval is refused. The customer requests changes: "keep 6 storeys, reduce floor-to-floor".
3. Brief changed to 3.3 m: height 19.8 m ✔. **G1** approved → **feasibility P01 issued**.
4. Attempt to issue concept → refused: G2 open.
5. **G2** approved with default build-ups (shown as ⚠ in the package, accepted as decisions). **G3** approved: achieved WWR 0.353 is within 0.30–0.45.
6. The footprint is then widened to 42 m: G1–G3 go **stale**, the new GFA of 4,536 m² breaks the target, and nothing more can be issued until the customer re-decides at G1.
