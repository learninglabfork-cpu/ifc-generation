"""Build the per-stage IDS files in specs/ids/ from one cumulative definition.

The IDS files are the information requirements (LOIN) the deliverable is
accepted against. They are generated rather than hand-edited so that stage N
always contains every requirement of stages 1..N-1, and so every file is valid
against the IDS 1.0 XSD. Run:  python scripts/build_ids.py
"""

from __future__ import annotations

import datetime
from pathlib import Path

from ifctester import ids

OUT = Path(__file__).resolve().parents[1] / "specs" / "ids"
IFC_VERSIONS = ["IFC4", "IFC4X3_ADD2"]

STAGES = {
    "feasibility": ("Stage 1 - Feasibility", "Massing, spatial structure and gross areas for feasibility appraisal and area schedules."),
    "concept": ("Stage 2 - Concept design", "Envelope walls and floor/roof slabs for concept review, coordination and early cost plan."),
    "developed": ("Stage 3 - Developed design", "Typed, material-assigned envelope with windows and base quantities for quantity take-off and energy analysis."),
}


def spec(name, entity, requirements, *, min_occurs=1, max_occurs="unbounded", predefined=None, description=None):
    s = ids.Specification(name=name, minOccurs=min_occurs, maxOccurs=max_occurs, ifcVersion=IFC_VERSIONS, description=description)
    s.applicability.append(ids.Entity(name=entity, predefinedType=predefined))
    s.requirements.extend(requirements)
    return s


def attr(name):
    return ids.Attribute(name=name, cardinality="required")


def prop(pset, name, data_type, value=None):
    return ids.Property(propertySet=pset, baseName=name, dataType=data_type, value=value, cardinality="required")


def part_of(entity, relation):
    return ids.PartOf(name=entity, relation=relation, cardinality="required")


def enum(*values):
    return ids.Restriction(options={"enumeration": list(values)}, base="string")


def requirements_for(stage: str) -> list[ids.Specification]:
    out = [
        # ---------------- Stage 1: feasibility ----------------
        spec("Exactly one project with a name", "IFCPROJECT", [attr("Name")], max_occurs=1),
        spec("Site is named and part of the project", "IFCSITE",
             [attr("Name"), part_of("IFCPROJECT", "IFCRELAGGREGATES")]),
        spec("Exactly one building with planning data", "IFCBUILDING", [
            attr("Name"),
            part_of("IFCSITE", "IFCRELAGGREGATES"),
            # Data type differs by schema (IFC4: IfcInteger, IFC4X3: IfcCountMeasure), so only presence is required.
            prop("Pset_BuildingCommon", "NumberOfStoreys", None),
            prop("Pset_BuildingCommon", "OccupancyType", "IFCLABEL"),
            prop("Qto_BuildingBaseQuantities", "GrossFloorArea", "IFCAREAMEASURE"),
            prop("Qto_BuildingBaseQuantities", "Height", "IFCLENGTHMEASURE"),
        ], max_occurs=1),
        spec("Storeys are named, have an elevation and a gross floor area", "IFCBUILDINGSTOREY", [
            attr("Name"),
            attr("Elevation"),
            part_of("IFCBUILDING", "IFCRELAGGREGATES"),
            prop("Qto_BuildingStoreyBaseQuantities", "GrossFloorArea", "IFCAREAMEASURE"),
            prop("Qto_BuildingStoreyBaseQuantities", "GrossHeight", "IFCLENGTHMEASURE"),
        ]),
        spec("Spaces belong to a storey and carry area quantities", "IFCSPACE", [
            attr("Name"),
            part_of("IFCBUILDINGSTOREY", "IFCRELAGGREGATES"),
            prop("Qto_SpaceBaseQuantities", "GrossFloorArea", "IFCAREAMEASURE"),
            prop("Qto_SpaceBaseQuantities", "Height", "IFCLENGTHMEASURE"),
        ]),
    ]
    if stage in ("concept", "developed"):
        out += [
            spec("External walls are contained in a storey and flagged external", "IFCWALL", [
                attr("Name"),
                part_of("IFCBUILDINGSTOREY", "IFCRELCONTAINEDINSPATIALSTRUCTURE"),
                prop("Pset_WallCommon", "IsExternal", "IFCBOOLEAN"),
                prop("Pset_WallCommon", "LoadBearing", "IFCBOOLEAN"),
            ]),
            spec("Slabs are contained in a storey with a meaningful type", "IFCSLAB", [
                attr("Name"),
                ids.Attribute(name="PredefinedType", value=enum("FLOOR", "ROOF", "BASESLAB"), cardinality="required"),
                part_of("IFCBUILDINGSTOREY", "IFCRELCONTAINEDINSPATIALSTRUCTURE"),
                prop("Pset_SlabCommon", "IsExternal", "IFCBOOLEAN"),
            ]),
            spec("A roof slab exists", "IFCSLAB", [attr("Name")], predefined="ROOF", max_occurs="unbounded"),
            spec("Spaces carry net floor area once the envelope exists", "IFCSPACE", [
                prop("Qto_SpaceBaseQuantities", "NetFloorArea", "IFCAREAMEASURE"),
            ]),
        ]
    if stage == "developed":
        out += [
            spec("Walls have a material and base quantities", "IFCWALL", [
                ids.Material(cardinality="required"),
                prop("Qto_WallBaseQuantities", "Length", "IFCLENGTHMEASURE"),
                prop("Qto_WallBaseQuantities", "Width", "IFCLENGTHMEASURE"),
                prop("Qto_WallBaseQuantities", "Height", "IFCLENGTHMEASURE"),
                prop("Qto_WallBaseQuantities", "NetSideArea", "IFCAREAMEASURE"),
                prop("Qto_WallBaseQuantities", "NetVolume", "IFCVOLUMEMEASURE"),
            ]),
            spec("Slabs have a material and base quantities", "IFCSLAB", [
                ids.Material(cardinality="required"),
                prop("Qto_SlabBaseQuantities", "Width", "IFCLENGTHMEASURE"),
                prop("Qto_SlabBaseQuantities", "GrossArea", "IFCAREAMEASURE"),
                prop("Qto_SlabBaseQuantities", "GrossVolume", "IFCVOLUMEMEASURE"),
            ]),
            spec("Windows fill an opening in a wall, sit in a storey and have overall dimensions", "IFCWINDOW", [
                attr("OverallWidth"),
                attr("OverallHeight"),
                # IDS 1.0 combined relation: fills an opening that voids a wall.
                part_of("IFCWALL", "IFCRELVOIDSELEMENT IFCRELFILLSELEMENT"),
                part_of("IFCBUILDINGSTOREY", "IFCRELCONTAINEDINSPATIALSTRUCTURE"),
                prop("Pset_WindowCommon", "IsExternal", "IFCBOOLEAN"),
                prop("Qto_WindowBaseQuantities", "Area", "IFCAREAMEASURE"),
            ], min_occurs=0),  # a zero window-to-wall ratio is a legitimate design
        ]
    return out


def build(date: str | None = None) -> list[Path]:
    OUT.mkdir(parents=True, exist_ok=True)
    date = date or datetime.date.today().isoformat()
    written = []
    for n, (stage, (title, purpose)) in enumerate(STAGES.items(), start=1):
        doc = ids.Ids(title=f"ifcgen {title}", version="0.1.0", date=date, purpose=purpose, milestone=title,
                      author="ifcgen@example.org", description=f"Cumulative information requirements up to {title}.")
        doc.specifications.extend(requirements_for(stage))
        path = OUT / f"{n}-{stage}.ids"
        doc.to_xml(str(path))
        written.append(path)
    return written


if __name__ == "__main__":
    for p in build():
        print("wrote", p.relative_to(OUT.parents[1]))
