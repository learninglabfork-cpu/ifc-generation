"""Minimum input data model.

The design brief is the *only* thing a user provides. Everything else in the
IFC deliverable (walls, slabs, openings, quantities, GUIDs, spatial structure)
is derived from it by deterministic rules in :mod:`ifcgen.generator`.

Validation happens here, before any IFC is written, so that an invalid brief
fails fast with a readable message instead of producing a broken model.
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from shapely.geometry import Polygon


class Stage(str, Enum):
    """Lifecycle stages supported by the generator (cumulative)."""

    FEASIBILITY = "feasibility"  # massing, spatial structure, areas
    CONCEPT = "concept"  # + envelope walls and slabs
    DEVELOPED = "developed"  # + openings/windows, types, materials, full quantities

    @property
    def level(self) -> int:
        return list(Stage).index(self) + 1

    def includes(self, other: "Stage") -> bool:
        return self.level >= other.level


class Project(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    site_name: str = "Default Site"
    building_name: str = "Building A"
    occupancy: str = Field(default="office", description="Free-text building use, written to Pset_BuildingCommon.OccupancyType")


class Location(BaseModel):
    """Optional geolocation written to IfcSite."""

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    elevation: float = Field(default=0.0, description="Site reference elevation above sea level, metres")


class Storeys(BaseModel):
    model_config = ConfigDict(extra="forbid")

    count: int = Field(ge=1, le=200)
    height: float = Field(ge=2.4, le=10.0, description="Floor-to-floor height, metres")


class Envelope(BaseModel):
    """Envelope parameters. All have defaults: only override what you know."""

    model_config = ConfigDict(extra="forbid")

    wall_thickness: float = Field(default=0.30, ge=0.05, le=1.5)
    slab_thickness: float = Field(default=0.25, ge=0.10, le=1.0)
    window_to_wall_ratio: float = Field(default=0.35, ge=0.0, le=0.8)
    window_width: float = Field(default=1.5, ge=0.4, le=6.0)
    sill_height: float = Field(default=0.9, ge=0.0, le=2.0)
    wall_material: str = "Concrete"
    slab_material: str = "Concrete"


class Requirements(BaseModel):
    """Customer acceptance targets. Checked automatically at the gate they belong to.

    These are *the customer's* criteria, not design inputs: the generator never reads them,
    so a model can be generated that misses a target, and the gate then forces a decision.
    """

    model_config = ConfigDict(extra="forbid")

    gfa_min: Optional[float] = Field(default=None, gt=0, description="Minimum gross floor area, m²")
    gfa_max: Optional[float] = Field(default=None, gt=0, description="Maximum gross floor area, m²")
    max_height: Optional[float] = Field(default=None, gt=0, description="Maximum building height (planning limit), m")
    wwr_min: Optional[float] = Field(default=None, ge=0, le=1)
    wwr_max: Optional[float] = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def _ranges(self) -> "Requirements":
        if self.gfa_min and self.gfa_max and self.gfa_min > self.gfa_max:
            raise ValueError("requirements.gfa_min is greater than gfa_max")
        if self.wwr_min is not None and self.wwr_max is not None and self.wwr_min > self.wwr_max:
            raise ValueError("requirements.wwr_min is greater than wwr_max")
        return self


class DesignBrief(BaseModel):
    """The complete user input. Only ``project``, ``footprint`` and ``storeys`` are mandatory."""

    model_config = ConfigDict(extra="forbid")

    stage: Stage = Stage.FEASIBILITY
    ifc_schema: str = Field(default="IFC4", pattern="^(IFC4|IFC4X3)$")
    project: Project
    location: Optional[Location] = None
    footprint: list[tuple[float, float]] = Field(
        min_length=3,
        description="Outer building outline in plan, metres, as [x, y] vertices (closed implicitly)",
    )
    storeys: Storeys
    envelope: Envelope = Envelope()
    requirements: Requirements = Requirements()

    @field_validator("footprint")
    @classmethod
    def _valid_polygon(cls, pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
        if len(pts) > 3 and pts[0] == pts[-1]:
            pts = pts[:-1]  # tolerate an explicitly closed ring
        poly = Polygon(pts)
        if not poly.is_valid:
            raise ValueError("footprint is not a simple polygon (self-intersecting or degenerate)")
        if poly.area < 1.0:
            raise ValueError(f"footprint area {poly.area:.3f} m² is too small")
        # Normalise orientation to counter-clockwise so 'inside' is always on the left.
        if not poly.exterior.is_ccw:
            pts = list(reversed(pts))
        # Reject zero-length / collinear edges, which would produce degenerate walls.
        n = len(pts)
        for i in range(n):
            (x0, y0), (x1, y1), (x2, y2) = pts[i - 1], pts[i], pts[(i + 1) % n]
            if abs(x1 - x2) + abs(y1 - y2) < 1e-6:
                raise ValueError(f"footprint has a zero-length edge at vertex {i}")
            cross = (x1 - x0) * (y2 - y1) - (y1 - y0) * (x2 - x1)
            if abs(cross) < 1e-9:
                raise ValueError(f"footprint vertex {i} is collinear with its neighbours; remove it")
        return [(float(x), float(y)) for x, y in pts]

    @model_validator(mode="after")
    def _cross_checks(self) -> "DesignBrief":
        poly = Polygon(self.footprint)
        t = self.envelope.wall_thickness
        inner = poly.buffer(-t, join_style="mitre")
        if inner.is_empty or inner.geom_type != "Polygon" or len(inner.exterior.coords) - 1 != len(self.footprint):
            raise ValueError(
                f"wall_thickness {t} m is too large for this footprint: the inner outline collapses or splits"
            )
        if self.envelope.slab_thickness >= self.storeys.height - 2.0:
            raise ValueError("slab_thickness leaves less than 2.0 m clear height per storey")
        return self

    # ----- derived values (single source of truth for docs, generator and tests) -----

    @property
    def footprint_area(self) -> float:
        return Polygon(self.footprint).area

    @property
    def gross_floor_area(self) -> float:
        return self.footprint_area * self.storeys.count

    @property
    def building_height(self) -> float:
        return self.storeys.count * self.storeys.height

    @property
    def window_height(self) -> float:
        """Window height derived from storey height: sill below, 0.6 m (head + slab) above."""
        return max(0.0, self.storeys.height - self.envelope.sill_height - self.envelope.slab_thickness - 0.35)
