# 4. Minimum input data

The principle: **ask the user only for what cannot be derived**, give every other parameter a sensible default, and validate before generating anything.

## The absolute minimum (stage 1)

```json
{
  "project": {"name": "Riverside Office"},
  "footprint": [[0, 0], [40, 0], [40, 18], [0, 18]],
  "storeys": {"count": 6, "height": 3.6}
}
```

These four values give a complete, IDS-compliant feasibility model. Adding `"stage": "developed"` to the **same** input produces a full envelope with windows, materials and quantities, using the defaults below.

## Full field reference

| Field | Required | Default | Rule / range | Used for |
|---|---|---|---|---|
| `stage` | – | `feasibility` | `feasibility` \| `concept` \| `developed` | Content level and IDS selection |
| `ifc_schema` | – | `IFC4` | `IFC4` \| `IFC4X3` (→ IFC4X3_ADD2) | Output schema |
| `project.name` | ✅ | – | 1–255 chars; also seeds GUIDs | `IfcProject.Name` |
| `project.site_name` | – | `Default Site` | | `IfcSite.Name` |
| `project.building_name` | – | `Building A` | | `IfcBuilding.Name` |
| `project.occupancy` | – | `office` | free text | `Pset_BuildingCommon.OccupancyType`, space names |
| `location.latitude/longitude` | – | none | ±90 / ±180 decimal degrees | `IfcSite.RefLatitude/RefLongitude` |
| `location.elevation` | – | `0` | metres | `IfcSite.RefElevation` |
| `footprint` | ✅ | – | ≥3 vertices, simple polygon, area ≥ 1 m², no zero-length edges or collinear vertices; any winding (normalised to CCW) | Building outline = outer face of walls |
| `storeys.count` | ✅ | – | 1–200 | Storeys, spaces, slabs |
| `storeys.height` | ✅ | – | 2.4–10.0 m floor-to-floor | Elevations, wall heights |
| `envelope.wall_thickness` | – | `0.30` | 0.05–1.5 m; inner outline must not collapse | Walls, net spaces |
| `envelope.slab_thickness` | – | `0.25` | 0.10–1.0 m; clear height ≥ 2.0 m | Slabs, wall heights |
| `envelope.window_to_wall_ratio` | – | `0.35` | 0–0.8 (0 = no windows) | Window count per wall |
| `envelope.window_width` | – | `1.5` | 0.4–6.0 m | Window size |
| `envelope.sill_height` | – | `0.9` | 0–2.0 m | Window position |
| `envelope.wall_material` / `slab_material` | – | `Concrete` | name | Material layer sets |
| `requirements.gfa_min/gfa_max` | – | none | m² | Customer target, checked at G1 (waivable) |
| `requirements.max_height` | – | none | m | Customer target, checked at G1 (waivable) |
| `requirements.wwr_min/wwr_max` | – | none | 0–1 | Customer target, checked against *achieved* WWR at G3 (waivable) |

`requirements` are never read by the generator. They are the customer's acceptance criteria, so a design can miss them and the gate then forces a decision (see [05](05-quality-gates.md)).

## Derivation rules (everything else)

| Derived value | Rule |
|---|---|
| Storey elevation | `i × storeys.height` |
| Wall height | `storeys.height − slab_thickness` (FFL to underside of slab above) |
| Wall geometry | One wall per footprint edge per storey. Outer face on the footprint, mitred inner face from the inward offset. |
| Slabs | `BASESLAB` at ground, `FLOOR` at each upper FFL, `ROOF` at building height. Top of slab = FFL. |
| Net space outline | Footprint offset inward by `wall_thickness` |
| Window height | `storeys.height − sill_height − slab_thickness − 0.35 m` (head zone); no windows if < 0.6 m |
| Windows per wall | `round(WWR × wall_length × storey_height / (width × height))`, capped so that 0.3 m of solid wall remains between windows and at the corners; evenly spaced |
| Quantities | Computed from the same numbers that drive geometry (GFA, volumes, wall net side area minus openings, etc.) |
| GUIDs | `uuid5` of project name + semantic element key (see [03](03-direct-generation-workflow.md#determinism-and-identity)) |

The achieved window-to-wall ratio is reported after generation (e.g. 0.394 for a 0.40 target), because windows come in whole units.

## Validation: fail before generating

Invalid input never reaches the generator. Examples of rejected briefs, all covered by `tests/test_pipeline.py`:

* self-intersecting ("bow-tie") footprint
* footprint smaller than 1 m²
* collinear vertex (redundant point that would create a zero-angle wall joint)
* wall thickness that makes the inner outline collapse or split
* zero storeys, or a storey height outside 2.4–10 m
* unknown keys (typos such as `"storey"` instead of `"storeys"` are errors, not silently ignored)

Front-ends can run the same checks client-side using [`specs/design-brief.schema.json`](../specs/design-brief.schema.json). Geometric checks (simplicity, offset collapse) run server-side only.
