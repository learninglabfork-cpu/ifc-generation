# 3. Direct generation workflow

```
 ┌──────────────┐   ┌──────────────────┐   ┌───────────────────┐   ┌──────────────────────┐
 │ Design brief │──▶│ Input validation │──▶│ Rule-based IFC    │──▶│ Automatic checks     │──▶ issue
 │ (JSON)       │   │ inputs.py        │   │ generator.py      │   │ validate.py          │
 └──────────────┘   │ pydantic+shapely │   │ IfcOpenShell API  │   │ IFC schema + EXPRESS │
        ▲           └──────────────────┘   └───────────────────┘   │ IDS (ifctester)      │
        │                  │ fail fast                              └──────────────────────┘
  form / sheet / API       ▼ readable error                                   │ fail → fix brief or rules
                                                                             ▼
                                                                  specs/ids/<stage>.ids
```

## What was removed from the traditional workflow

| Traditional step | Here |
|---|---|
| Manual modelling in authoring software | Replaced by deterministic rules |
| IFC export mapping (categories → classes, parameters → psets) | None: entities and standard psets are written natively |
| Fixing export artefacts (wrong containment, missing quantities, unit issues) | Cannot occur: containment, units (SI metres) and quantities are set by construction |
| Manual model checking | IDS run automatically on every generation, plus `pytest` in CI |
| Licences for authoring and checking tools | Only open-source Python packages: IfcOpenShell, ifctester, pydantic, shapely |

## Components

* **`src/ifcgen/inputs.py`**: the `DesignBrief` model. Its JSON Schema is exported to [`specs/design-brief.schema.json`](../specs/design-brief.schema.json), so any front-end (a web form, Excel/Power Automate, a configurator) can validate input before sending it.
* **`src/ifcgen/generator.py`**: one method per element family (`_spatial_structure`, `_spaces`, `_slabs`, `_walls`, `_window`). Each writes geometry, containment, psets and qtos together, so information never lags geometry.
* **`src/ifcgen/validate.py`**: IFC schema and EXPRESS-rule validation, plus the IDS check for the brief's stage.
* **`scripts/build_ids.py`**: the single source for all IDS files. Re-run it after changing requirements and commit the regenerated `.ids`.

## Determinism and identity

`GlobalId = compress(uuid5(namespace, "<project name>/<element key>"))`, where the key is semantic: `wall/<storey>/<edge>`, `slab/<level>`, `window/<storey>/<edge>/<n>`. Consequences:

* Re-generating an unchanged brief yields identical element GUIDs, so revisions diff cleanly.
* Raising the stage keeps existing elements' identities.
* Changing the number of footprint edges or storeys changes only the affected keys.

> Renaming the project changes every GUID. Treat `project.name` as an identifier, or add an explicit `project.id` before production use.

## MVD vs IDS

* An **MVD** (Model View Definition) tells software which *subset of IFC* to expect, mainly the geometry and relationship types. It is declared in the STEP header (`FILE_DESCRIPTION`): Reference View for stages 1–2 (extrusions only, no voids) and Design Transfer View for stage 3 (opening voids and fills).
* An **IDS** states *which information must exist* on which objects: entities, attributes, psets, quantities, materials and relationships. It is the project-specific contract and the thing the client actually checks.
* buildingSMART is moving from MVD certification towards IDS-based requirements, especially for IFC4X3. This project therefore treats **IDS as the acceptance gate** and the MVD declaration as information for receiving software.

## Customer decision points

The pipeline above runs without people. The customer joins at four gates (G0 requirements, G1 massing, G2 envelope, G3 facade), where they approve, waive their own targets or request changes. A stage can only be *issued* once its gates are approved and still current. See [05 – Quality-gated delivery](05-quality-gates.md).

## Extending the generator (recipe)

1. Decide the use case and which information it *needs*. Write that as IDS specs in `scripts/build_ids.py` first.
2. Ask: can it be derived from the existing brief? If yes, add a rule. If no, add the **smallest** new brief field, with a default where a sensible one exists, and a validator.
3. Add the generator method (geometry + containment + psets + qtos together).
4. Add tests: a positive one (IDS passes) and a negative one (an earlier-stage or invalid model fails).
5. Assign any new brief field to the gate whose decision it belongs to (`GATES` in `process.py`). If only the customer can know it, add it to `must_provide`. If the customer has a target for it, add a waivable requirement check.
