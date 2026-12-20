# 1. Strategy and feasibility

## Goal

Produce IFC deliverables **directly from design data**. Today's usual chain is:

```
requirements → manual modelling in an authoring tool (Revit, ArchiCAD…) → IFC export → fix export issues → check → issue
```

This project replaces it with:

```
minimum design brief (JSON) → validate → deterministic generator (IfcOpenShell) → IFC → automatic IDS check → issue
```

The IFC file is no longer exported from a model made by hand. It is **computed** from the brief.

## Why this is feasible

| Question | Assessment |
|---|---|
| Can IFC be written without an authoring tool? | Yes. IfcOpenShell (LGPL) writes IFC2X3/IFC4/IFC4X3 natively, including geometry, openings, types, materials, property sets and quantities. This repo shows it. |
| Can requirements be machine-checked? | Yes. IDS 1.0 (buildingSMART, 2024) is a machine-readable standard for information requirements, and `ifctester` runs it. Every generated file is checked automatically. |
| Is the output usable downstream? | The output passes IFC schema and EXPRESS rule validation and uses only standard `Pset_*` / `Qto_*` sets, so any IFC4 viewer, checker, QTO or energy tool can read it. |
| Is it repeatable? | The generator is deterministic. The same brief always yields the same model, including `GlobalId`s, so revisions can be diffed and identities persist between issues. |

## Where it fits, and where it doesn't

Direct generation pays off when the building can be **described by rules**:

* **Good fit:** feasibility and massing studies, option studies (many variants of one brief), repetitive or typological buildings (offices, residential blocks, warehouses, schools, car parks), configurators, early cost and area planning, and digital-twin seeding from tabular data.
* **Poor fit (for now):** bespoke architectural geometry, detailed MEP coordination and fabrication-level detail. These stay in authoring tools, and the generated model can be their **starting point** (open the IFC in Bonsai, or import it as a reference).

## Main risks and how they are handled

| Risk | Mitigation |
|---|---|
| Garbage in, garbage out | Strict input schema (`pydantic`): unknown fields are rejected, geometry is checked (simple polygon, area, collinear points, wall thickness vs footprint), and ranges are checked for every number. |
| Silent requirement drift | IDS per stage, generated from one cumulative definition (`scripts/build_ids.py`), and checked in CI by the tests. |
| Schema differences (IFC4 vs IFC4X3) | Both are tested. Known divergences are handled explicitly (e.g. `FootprintArea` vs `FootPrintArea`, and `NumberOfStoreys` IfcInteger vs IfcCountMeasure). |
| Receiving software expects an MVD | The STEP header declares the MVD (see [03](03-direct-generation-workflow.md#mvd-vs-ids)). IDS is the acceptance contract. |
| Scope creep in the rules | Each stage adds a bounded set of rules. New element kinds come in as new rule modules with their own IDS specifications and tests. |

## Decision gates

1. **Feasibility (this repo, v0.1):** prove brief → IFC → IDS-pass end to end for an envelope-only building. ✅
2. **Pilot:** agree the IDS with the client or employer for one real project. Extend the brief only where the IDS demands information that cannot be derived.
3. **Production:** add element rule sets (cores, internal partitions, structure grid, MEP zones), an input front-end (form, spreadsheet or API) that emits the brief JSON, and CI that publishes the IFC and IDS report for each brief revision.
