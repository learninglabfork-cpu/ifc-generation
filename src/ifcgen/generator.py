"""Direct transformation: DesignBrief (raw design data) -> IFC deliverable.

No authoring tool sits in between. Every entity is derived from the brief by
explicit, deterministic rules, so the same brief always yields the same model
(including GlobalIds), and a changed brief yields a model whose unchanged
elements keep their identity across issues.

Geometry conventions
--------------------
* Units are metres / square metres / cubic metres.
* Storey *i* has its finished floor level (FFL) at ``i * storey_height``.
* The floor slab of storey *i* sits directly below FFL (top of slab = FFL).
* External walls run from FFL up to the underside of the slab above.
* The roof slab sits on the top storey, its top at the building height.
* Walls are mitred at corners: the footprint is the *outer* face of the envelope.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import ifcopenshell
import ifcopenshell.api.aggregate
import ifcopenshell.api.context
import ifcopenshell.api.feature
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.project
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.type
import ifcopenshell.api.unit
import ifcopenshell.guid
import ifcopenshell.util.element
from shapely.geometry import Polygon

from .inputs import DesignBrief, Stage

_GUID_NAMESPACE = uuid.UUID("6f1c2a9e-7d3b-4c8a-9e51-2b0f4d6a8c13")

IFC_SCHEMAS = {"IFC4": "IFC4", "IFC4X3": "IFC4X3_ADD2"}

# Declared in the STEP header. IDS (specs/ids) is the actual acceptance contract;
# the MVD declaration tells receiving software which geometry subset to expect.
MVD_BY_STAGE = {
    Stage.FEASIBILITY: "ReferenceView_V1.2",
    Stage.CONCEPT: "ReferenceView_V1.2",
    Stage.DEVELOPED: "DesignTransferView_V1.0",  # opening voids are outside Reference View
}

WINDOW_FRAME_DEPTH = 0.08
WINDOW_MIN_GAP = 0.3  # clear wall between windows and at wall ends, metres
OPENING_TOLERANCE = 0.02


@dataclass
class GenerationReport:
    stage: str
    ifc_schema: str
    footprint_area: float
    gross_floor_area: float
    building_height: float
    storeys: int
    walls: int = 0
    slabs: int = 0
    windows: int = 0
    achieved_wwr: float = 0.0

    def as_dict(self) -> dict:
        return {k: (round(v, 3) if isinstance(v, float) else v) for k, v in self.__dict__.items()}


# --------------------------------------------------------------------------- helpers


def _translation(x: float = 0.0, y: float = 0.0, z: float = 0.0) -> np.ndarray:
    m = np.eye(4)
    m[:3, 3] = (x, y, z)
    return m


def _frame(origin_xy, x_axis_xy, z: float) -> np.ndarray:
    """4x4 matrix with origin at (x, y, z), local X along ``x_axis_xy`` and Z up."""
    ux, uy = x_axis_xy
    m = np.eye(4)
    m[:3, 0] = (ux, uy, 0.0)
    m[:3, 1] = (-uy, ux, 0.0)
    m[:3, 2] = (0.0, 0.0, 1.0)
    m[:3, 3] = (origin_xy[0], origin_xy[1], z)
    return m


def inner_outline(footprint: list[tuple[float, float]], t: float) -> list[tuple[float, float]]:
    """Mitred inward offset of a CCW polygon; vertex *i* corresponds to footprint vertex *i*."""
    n = len(footprint)
    pts = np.asarray(footprint, dtype=float)
    out = []
    for i in range(n):
        p_prev, p, p_next = pts[i - 1], pts[i], pts[(i + 1) % n]
        da = (p - p_prev) / np.linalg.norm(p - p_prev)
        db = (p_next - p) / np.linalg.norm(p_next - p)
        na = np.array([-da[1], da[0]])  # inward (left) normals for a CCW ring
        nb = np.array([-db[1], db[0]])
        bis = na + nb
        bis /= np.linalg.norm(bis)
        out.append(tuple(p + bis * (t / float(bis @ na))))
    return out


@dataclass
class DeliveryStatus:
    """Written to IfcProject as ``ifcgen_Delivery`` so every file states its own maturity."""

    status: str = "DRAFT"  # DRAFT | ISSUED
    revision: str = ""
    brief_hash: str = ""
    gates_approved: str = ""
    assumed_inputs: str = ""


class _Builder:
    def __init__(self, brief: DesignBrief, delivery: DeliveryStatus | None = None):
        self.brief = brief
        self.delivery = delivery or DeliveryStatus()
        self.stage = brief.stage
        self.schema = IFC_SCHEMAS[brief.ifc_schema]
        self.f = ifcopenshell.api.project.create_file(version=self.schema)
        self.report = GenerationReport(
            stage=self.stage.value,
            ifc_schema=self.schema,
            footprint_area=brief.footprint_area,
            gross_floor_area=brief.gross_floor_area,
            building_height=brief.building_height,
            storeys=brief.storeys.count,
        )

    # ---- primitives -------------------------------------------------------

    def guid(self, key: str) -> str:
        return ifcopenshell.guid.compress(uuid.uuid5(_GUID_NAMESPACE, f"{self.brief.project.name}/{key}").hex)

    def create(self, ifc_class: str, key: str, name: str, predefined_type: str | None = None):
        el = ifcopenshell.api.root.create_entity(self.f, ifc_class=ifc_class, name=name, predefined_type=predefined_type)
        el.GlobalId = self.guid(key)
        return el

    def extrusion(self, profile_xy, depth: float, z0: float = 0.0):
        f = self.f
        pts = [f.createIfcCartesianPoint((float(x), float(y))) for x, y in profile_xy]
        curve = f.createIfcPolyline(pts + [pts[0]])
        profile = f.createIfcArbitraryClosedProfileDef("AREA", None, curve)
        position = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint((0.0, 0.0, float(z0))))
        return f.createIfcExtrudedAreaSolid(profile, position, f.createIfcDirection((0.0, 0.0, 1.0)), float(depth))

    def box(self, dx: float, dy: float, dz: float):
        return self.extrusion([(0, 0), (dx, 0), (dx, dy), (0, dy)], dz)

    def assign_body(self, product, solid):
        rep = self.f.createIfcShapeRepresentation(self.body, "Body", "SweptSolid", [solid])
        ifcopenshell.api.geometry.assign_representation(self.f, product=product, representation=rep)

    def place(self, product, matrix):
        ifcopenshell.api.geometry.edit_object_placement(self.f, product=product, matrix=matrix, is_si=True)

    def pset(self, product, name: str, props: dict):
        ps = ifcopenshell.api.pset.add_pset(self.f, product=product, name=name)
        ifcopenshell.api.pset.edit_pset(self.f, pset=ps, properties=props)

    def qto(self, product, name: str, props: dict):
        q = ifcopenshell.api.pset.add_qto(self.f, product=product, name=name)
        ifcopenshell.api.pset.edit_qto(self.f, qto=q, properties={k: float(v) for k, v in props.items()})

    def layer_set_type(self, ifc_class: str, key: str, name: str, material_name: str, thickness: float):
        f = self.f
        el_type = self.create(ifc_class, key, name)
        material = self._material(material_name)
        layer_set = ifcopenshell.api.material.add_material_set(f, name=name, set_type="IfcMaterialLayerSet")
        layer = ifcopenshell.api.material.add_layer(f, layer_set=layer_set, material=material)
        ifcopenshell.api.material.edit_layer(f, layer=layer, attributes={"LayerThickness": float(thickness)})
        ifcopenshell.api.material.assign_material(f, products=[el_type], type="IfcMaterialLayerSet", material=layer_set)
        return el_type

    def _layer_usage(self, occurrences, el_type, direction: str, sense: str):
        """Occurrences reference the type's layer set through an IfcMaterialLayerSetUsage."""
        layer_set = ifcopenshell.util.element.get_material(el_type)
        usage = self.f.createIfcMaterialLayerSetUsage(layer_set, direction, sense, 0.0)
        self.f.createIfcRelAssociatesMaterial(ifcopenshell.guid.new(), None, None, None, list(occurrences), usage)

    def _material(self, name: str):
        for m in self.f.by_type("IfcMaterial"):
            if m.Name == name:
                return m
        return ifcopenshell.api.material.add_material(self.f, name=name, category=name.lower())

    # ---- model ------------------------------------------------------------

    def build(self) -> ifcopenshell.file:
        self._header()
        self._project()
        self._spatial_structure()
        self._spaces()
        if self.stage.includes(Stage.CONCEPT):
            self._slabs()
            self._walls()
        return self.f

    def _header(self):
        self.f.header.file_description.description = (f"ViewDefinition [{MVD_BY_STAGE[self.stage]}]",)
        self.f.header.file_name.name = f"{self.brief.project.name}.ifc"
        if self.delivery.status != "ISSUED":
            self.f.header.file_description.description += ("Status [DRAFT - not for issue]",)
        self.f.header.file_name.organization = ("",)
        self.f.header.file_name.author = ("",)
        self.f.header.file_name.preprocessor_version = f"IfcOpenShell {ifcopenshell.version}"
        self.f.header.file_name.originating_system = "ifcgen (direct data-to-IFC generator)"

    def _project(self):
        f, b = self.f, self.brief
        self.project = self.create("IfcProject", "project", b.project.name)
        units = [
            ifcopenshell.api.unit.add_si_unit(f, unit_type="LENGTHUNIT"),
            ifcopenshell.api.unit.add_si_unit(f, unit_type="AREAUNIT"),
            ifcopenshell.api.unit.add_si_unit(f, unit_type="VOLUMEUNIT"),
            ifcopenshell.api.unit.add_si_unit(f, unit_type="PLANEANGLEUNIT"),
        ]
        ifcopenshell.api.unit.assign_unit(f, units=units)
        d = self.delivery
        self.pset(self.project, "ifcgen_Delivery", {
            "Stage": self.stage.value,
            "Status": d.status,
            "Revision": d.revision or "-",
            "BriefHash": d.brief_hash or "-",
            "GatesApproved": d.gates_approved or "-",
            "AssumedInputs": d.assumed_inputs or "-",
        })
        model = ifcopenshell.api.context.add_context(f, context_type="Model")
        self.body = ifcopenshell.api.context.add_context(
            f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=model
        )

    def _spatial_structure(self):
        f, b = self.f, self.brief
        self.site = self.create("IfcSite", "site", b.project.site_name)
        if b.location:
            self.site.RefLatitude = _dms(b.location.latitude)
            self.site.RefLongitude = _dms(b.location.longitude)
            self.site.RefElevation = b.location.elevation
        self.building = self.create("IfcBuilding", "building", b.project.building_name)
        ifcopenshell.api.aggregate.assign_object(f, products=[self.site], relating_object=self.project)
        ifcopenshell.api.aggregate.assign_object(f, products=[self.building], relating_object=self.site)
        self.place(self.site, np.eye(4))
        self.place(self.building, np.eye(4))

        footprint_key = "FootprintArea" if self.schema == "IFC4" else "FootPrintArea"
        self.pset(self.building, "Pset_BuildingCommon", {
            "NumberOfStoreys": b.storeys.count,
            "OccupancyType": b.project.occupancy,
            "GrossPlannedArea": round(b.gross_floor_area, 3),
        })
        self.qto(self.building, "Qto_BuildingBaseQuantities", {
            "Height": b.building_height,
            footprint_key: b.footprint_area,
            "GrossFloorArea": b.gross_floor_area,
            "GrossVolume": b.footprint_area * b.building_height,
        })

        h = b.storeys.height
        perimeter = Polygon(b.footprint).length
        self.storeys = []
        for i in range(b.storeys.count):
            st = self.create("IfcBuildingStorey", f"storey/{i}", _storey_name(i))
            st.Elevation = i * h
            ifcopenshell.api.aggregate.assign_object(f, products=[st], relating_object=self.building)
            self.place(st, _translation(z=i * h))
            self.qto(st, "Qto_BuildingStoreyBaseQuantities", {
                "GrossHeight": h,
                "GrossPerimeter": perimeter,
                "GrossFloorArea": b.footprint_area,
                "GrossVolume": b.footprint_area * h,
            })
            self.storeys.append(st)

    def _spaces(self):
        """One space per storey. Gross (footprint) at feasibility; net (inside walls) once walls exist."""
        b = self.brief
        h = b.storeys.height
        has_walls = self.stage.includes(Stage.CONCEPT)
        outline = inner_outline(b.footprint, b.envelope.wall_thickness) if has_walls else b.footprint
        net = Polygon(outline)
        height = h - b.envelope.slab_thickness if has_walls else h
        for i, st in enumerate(self.storeys):
            sp = self.create("IfcSpace", f"space/{i}", f"{_storey_name(i)} - {b.project.occupancy.title()}", "INTERNAL")
            sp.LongName = f"{b.project.occupancy.title()} floor plate"
            ifcopenshell.api.aggregate.assign_object(self.f, products=[sp], relating_object=st)
            self.place(sp, _translation(z=i * h))
            self.assign_body(sp, self.extrusion(outline, height))
            qto = {
                "Height": height,
                "GrossFloorArea": b.footprint_area,
                "GrossPerimeter": Polygon(b.footprint).length,
                "GrossVolume": b.footprint_area * h,
            }
            if has_walls:
                qto.update({"NetFloorArea": net.area, "NetPerimeter": net.length, "NetVolume": net.area * height})
            self.qto(sp, "Qto_SpaceBaseQuantities", qto)
            self.pset(sp, "Pset_SpaceCommon", {"IsExternal": False, "GrossPlannedArea": round(b.footprint_area, 3)})

    def _slabs(self):
        b, f = self.brief, self.f
        e, h = b.envelope, b.storeys.height
        fp = Polygon(b.footprint)
        developed = self.stage.includes(Stage.DEVELOPED)
        slab_type = None
        if developed:
            slab_type = self.layer_set_type("IfcSlabType", "type/slab", f"Slab {e.slab_material} {int(e.slab_thickness * 1000)}",
                                            e.slab_material, e.slab_thickness)
        levels = [(i, "BASESLAB" if i == 0 else "FLOOR", self.storeys[i], i * h) for i in range(b.storeys.count)]
        levels.append((b.storeys.count, "ROOF", self.storeys[-1], b.building_height))
        slabs = []
        for i, ptype, storey, top in levels:
            name = "Roof Slab" if ptype == "ROOF" else f"Floor Slab {_storey_name(i)}"
            slab = self.create("IfcSlab", f"slab/{i}", name, ptype)
            ifcopenshell.api.spatial.assign_container(f, products=[slab], relating_structure=storey)
            self.place(slab, _translation(z=top - e.slab_thickness))
            self.assign_body(slab, self.extrusion(b.footprint, e.slab_thickness))
            self.pset(slab, "Pset_SlabCommon", {"IsExternal": ptype in ("ROOF", "BASESLAB"), "LoadBearing": True})
            if developed:
                self.qto(slab, "Qto_SlabBaseQuantities", {
                    "Width": e.slab_thickness,
                    "Perimeter": fp.length,
                    "GrossArea": fp.area,
                    "NetArea": fp.area,
                    "GrossVolume": fp.area * e.slab_thickness,
                    "NetVolume": fp.area * e.slab_thickness,
                })
            slabs.append(slab)
        if slab_type is not None:
            ifcopenshell.api.type.assign_type(f, related_objects=slabs, relating_type=slab_type, should_map_representations=False)
            self._layer_usage(slabs, slab_type, direction="AXIS3", sense="POSITIVE")
        self.report.slabs = len(slabs)

    def _walls(self):
        b, f = self.brief, self.f
        e, h = b.envelope, b.storeys.height
        t = e.wall_thickness
        wall_h = h - e.slab_thickness
        developed = self.stage.includes(Stage.DEVELOPED)
        outer = np.asarray(b.footprint)
        inner = np.asarray(inner_outline(b.footprint, t))
        n = len(outer)

        wall_type = window_type = None
        if developed:
            wall_type = self.layer_set_type("IfcWallType", "type/wall", f"Ext Wall {e.wall_material} {int(t * 1000)}",
                                            e.wall_material, t)
            if b.window_height >= 0.6 and e.window_to_wall_ratio > 0:
                window_type = self.create("IfcWindowType", "type/window", f"Window {int(e.window_width * 1000)}x{int(b.window_height * 1000)}", "WINDOW")
                window_type.PartitioningType = "SINGLE_PANEL"

        walls, windows = [], []
        glazed = gross_facade = 0.0
        for s, storey in enumerate(self.storeys):
            for i in range(n):
                p0, p1 = outer[i], outer[(i + 1) % n]
                q0, q1 = inner[i], inner[(i + 1) % n]
                L = float(np.linalg.norm(p1 - p0))
                u = (p1 - p0) / L
                nrm = np.array([-u[1], u[0]])
                local = lambda q: (float((q - p0) @ u), float((q - p0) @ nrm))  # noqa: E731
                profile = [(0.0, 0.0), (L, 0.0), local(q1), local(q0)]
                matrix = _frame(p0, u, s * h)

                wall = self.create("IfcWall", f"wall/{s}/{i}", f"Ext Wall {_storey_name(s)}-{i + 1:02d}", "SOLIDWALL")
                ifcopenshell.api.spatial.assign_container(f, products=[wall], relating_structure=storey)
                self.place(wall, matrix)
                self.assign_body(wall, self.extrusion(profile, wall_h))
                self.pset(wall, "Pset_WallCommon", {"IsExternal": True, "LoadBearing": True})
                walls.append(wall)

                opening_area = 0.0
                if window_type is not None:
                    for k, x0 in enumerate(self._window_positions(L, h)):
                        windows.append(self._window(wall, storey, matrix, x0, f"{s}/{i}/{k}", window_type))
                        opening_area += e.window_width * b.window_height
                glazed += opening_area
                gross_facade += L * h

                if developed:
                    centre_len = (L + float(np.linalg.norm(q1 - q0))) / 2
                    profile_area = Polygon(profile).area
                    self.qto(wall, "Qto_WallBaseQuantities", {
                        "Length": centre_len,
                        "Width": t,
                        "Height": wall_h,
                        "GrossSideArea": L * wall_h,
                        "NetSideArea": L * wall_h - opening_area,
                        "GrossVolume": profile_area * wall_h,
                        "NetVolume": profile_area * wall_h - opening_area * t,
                    })

        if wall_type is not None:
            ifcopenshell.api.type.assign_type(f, related_objects=walls, relating_type=wall_type, should_map_representations=False)
            # Layers start at the outer face (local y = 0) and grow inward (+y).
            self._layer_usage(walls, wall_type, direction="AXIS2", sense="POSITIVE")
        if window_type is not None and windows:
            ifcopenshell.api.type.assign_type(f, related_objects=windows, relating_type=window_type, should_map_representations=False)
        self.report.walls = len(walls)
        self.report.windows = len(windows)
        self.report.achieved_wwr = glazed / gross_facade if gross_facade else 0.0

    def _window_positions(self, wall_length: float, storey_height: float) -> list[float]:
        """Evenly spaced windows approximating the target window-to-wall ratio (by facade area, floor-to-floor)."""
        b, e = self.brief, self.brief.envelope
        usable = wall_length - 2 * e.wall_thickness
        ww, wh = e.window_width, b.window_height
        n_max = math.floor((usable - WINDOW_MIN_GAP) / (ww + WINDOW_MIN_GAP)) if usable > ww + 2 * WINDOW_MIN_GAP else 0
        n_target = round(e.window_to_wall_ratio * wall_length * storey_height / (ww * wh))
        n = max(0, min(n_max, n_target))
        if n == 0:
            return []
        pitch = usable / n
        return [e.wall_thickness + pitch * (k + 0.5) - ww / 2 for k in range(n)]

    def _window(self, wall, storey, wall_matrix, x0: float, key: str, window_type):
        b, f = self.brief, self.f
        e = b.envelope
        t, ww, wh = e.wall_thickness, e.window_width, b.window_height
        tol = OPENING_TOLERANCE

        opening = self.create("IfcOpeningElement", f"opening/{key}", f"Opening {key}", "OPENING")
        self.place(opening, wall_matrix @ _translation(x0, -tol, e.sill_height))
        self.assign_body(opening, self.box(ww, t + 2 * tol, wh))
        ifcopenshell.api.feature.add_feature(f, feature=opening, element=wall)

        window = self.create("IfcWindow", f"window/{key}", f"Window {key}", "WINDOW")
        window.OverallWidth, window.OverallHeight = ww, wh
        ifcopenshell.api.spatial.assign_container(f, products=[window], relating_structure=storey)
        self.place(window, wall_matrix @ _translation(x0, (t - WINDOW_FRAME_DEPTH) / 2, e.sill_height))
        self.assign_body(window, self.box(ww, WINDOW_FRAME_DEPTH, wh))
        ifcopenshell.api.feature.add_filling(f, opening=opening, element=window)
        self.pset(window, "Pset_WindowCommon", {"IsExternal": True})
        self.qto(window, "Qto_WindowBaseQuantities", {"Width": ww, "Height": wh, "Area": ww * wh, "Perimeter": 2 * (ww + wh)})
        return window


def _storey_name(i: int) -> str:
    return "Ground Floor" if i == 0 else f"Level {i:02d}"


def _dms(value: float) -> tuple[int, int, int, int]:
    """Decimal degrees -> IfcCompoundPlaneAngleMeasure (deg, min, sec, millionths), sign on every component."""
    sign = -1 if value < 0 else 1
    v = abs(value)
    deg = int(v)
    minutes = int((v - deg) * 60)
    seconds_f = ((v - deg) * 60 - minutes) * 60
    sec = int(seconds_f)
    micro = int(round((seconds_f - sec) * 1_000_000))
    if micro == 1_000_000:
        sec, micro = sec + 1, 0
    return (sign * deg, sign * minutes, sign * sec, sign * micro)


def generate(brief: DesignBrief, delivery: DeliveryStatus | None = None) -> tuple[ifcopenshell.file, GenerationReport]:
    builder = _Builder(brief, delivery)
    model = builder.build()
    return model, builder.report


def generate_to_path(brief: DesignBrief, path: str | Path) -> GenerationReport:
    model, report = generate(brief)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    model.write(str(path))
    return report
