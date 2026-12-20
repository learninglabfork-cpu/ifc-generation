# 2. Use cases by lifecycle stage

Stages are cumulative. Each stage adds inputs only where information **cannot be derived**, and its IDS contains every requirement of the stages before it. Stage names follow the usual RIBA / ISO 19650 progression. Map them to your own plan of work as needed.

## Summary

| | Stage 1 – Feasibility | Stage 2 – Concept design | Stage 3 – Developed design |
|---|---|---|---|
| **Use cases** | Site capacity and massing study, area schedule (GFA), early planning check | Design review, coordination reference, elemental cost plan | Quantity take-off, energy and daylight analysis (WWR), handover to detailed design |
| **Required inputs** | project name, footprint polygon, storey count, storey height | *(none extra: defaults apply)* | *(none extra: defaults apply)* |
| **Optional inputs** | site / building names, occupancy, geolocation | wall and slab thickness | window-to-wall ratio, window width, sill height, wall and slab materials |
| **IFC content** | `IfcProject` › `IfcSite` › `IfcBuilding` › `IfcBuildingStorey` ×n › `IfcSpace` (gross floor plate) | + external `IfcWall` per edge per storey (mitred), `IfcSlab` BASESLAB/FLOOR/ROOF, net spaces | + `IfcWallType`/`IfcSlabType` with `IfcMaterialLayerSet`, `IfcOpeningElement` voids, `IfcWindow` fills, `IfcWindowType` |
| **Information (LOIN)** | `Pset_BuildingCommon`, `Qto_BuildingBaseQuantities`, `Qto_BuildingStoreyBaseQuantities`, `Qto_SpaceBaseQuantities` (gross) | + `Pset_WallCommon` (IsExternal, LoadBearing), `Pset_SlabCommon`, net space areas | + materials, `Qto_WallBaseQuantities`, `Qto_SlabBaseQuantities`, `Qto_WindowBaseQuantities`, `Pset_WindowCommon` |
| **Acceptance contract** | [`specs/ids/1-feasibility.ids`](../specs/ids/1-feasibility.ids) | [`specs/ids/2-concept.ids`](../specs/ids/2-concept.ids) | [`specs/ids/3-developed.ids`](../specs/ids/3-developed.ids) |
| **Declared MVD** | IFC4 Reference View | IFC4 Reference View | IFC4 Design Transfer View (opening voids) |

The same brief can be issued at any stage: `ifcgen generate brief.json --stage concept`. Moving up a stage never changes the `GlobalId` of an element that already existed, so stage 2 walls are the same objects at stage 3.

## Stage 1 – Feasibility

* **Question answered:** "How much building fits, and what are its areas?"
* **Input (minimum):** 4 values: name, outline, number of storeys, floor-to-floor height.
* **Deliverable:** spatial structure with gross areas and volumes. One `IfcSpace` per storey represents the gross floor plate, extruded floor-to-floor.
* **Typical consumers:** area schedules, planning submissions, massing in viewers, early cost per m² GFA.

## Stage 2 – Concept design

* **Question answered:** "What does the envelope look like and how much of it is there?"
* **Derived (no new input):** external walls (one per footprint edge per storey, mitred at corners, footprint = outer face); floor slabs at each FFL; roof slab; net spaces inside the walls.
* **Typical consumers:** design review, clash and coordination reference, elemental cost plans (wall area, slab area).

## Stage 3 – Developed design

* **Question answered:** "What exactly is the envelope made of, and how much glazing is there?"
* **Derived:** window count and positions per wall from the target window-to-wall ratio; window height from storey height, sill height and slab thickness; opening voids; types; layer-set materials; full base quantities (net of openings).
* **Typical consumers:** QTO, energy models (WWR per facade), specification, and the starting model for detailed design.

## Out of scope for v0.1 (candidates for next stages)

| Next stage | Additional minimum input | Derived content |
|---|---|---|
| Structure | grid spacing, column size | `IfcGrid`, `IfcColumn`, `IfcBeam` |
| Cores and circulation | core position(s), lift/stair counts | `IfcStair`, `IfcTransportElement`, shaft spaces |
| Internal layout | room programme (name, area, count) | `IfcSpace` per room, `IfcWall` partitions, `IfcZone` |
| Handover / FM | asset register fields | COBie-aligned property sets, classification references |
