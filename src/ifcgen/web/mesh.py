"""IFC -> compact triangle meshes for the browser viewer, plus element properties on demand.

Geometry is tessellated server-side with IfcOpenShell (openings already cut), so the
browser only needs three.js. Results are cached next to the IFC file.
"""

from __future__ import annotations

import base64
import json
import multiprocessing
from pathlib import Path

import numpy as np
import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element as E

VIEW_CLASSES = ("IfcWall", "IfcSlab", "IfcWindow", "IfcSpace")


def _b64(a: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()


def model_meshes(ifc_path: str | Path) -> dict:
    ifc_path = Path(ifc_path)
    cache = ifc_path.with_suffix(".mesh.json")
    if cache.exists() and cache.stat().st_mtime >= ifc_path.stat().st_mtime:
        return json.loads(cache.read_text())
    f = ifcopenshell.open(str(ifc_path))
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    products = [p for c in VIEW_CLASSES for p in f.by_type(c)]
    elements = []
    if products:
        it = ifcopenshell.geom.iterator(settings, f, max(1, min(4, multiprocessing.cpu_count())), include=products)
        if it.initialize():
            while True:
                shape = it.get()
                el = f.by_id(shape.id)
                verts = np.asarray(shape.geometry.verts, dtype=np.float32)
                faces = np.asarray(shape.geometry.faces, dtype=np.uint32)
                storey = E.get_container(el) or (E.get_aggregate(el) if el.is_a("IfcSpace") else None)
                elements.append({
                    "guid": el.GlobalId, "cls": el.is_a(), "name": el.Name or "", "storey": storey.Name if storey else "",
                    "verts": _b64(verts), "faces": _b64(faces),
                })
                if not it.next():
                    break
    project = f.by_type("IfcProject")[0]
    out = {"schema": f.schema, "project": project.Name,
           "delivery": E.get_psets(project).get("ifcgen_Delivery", {}),
           "header": list(f.header.file_description.description), "elements": elements}
    cache.write_text(json.dumps(out))
    return out


def element_properties(ifc_path: str | Path, guid: str) -> dict:
    f = ifcopenshell.open(str(ifc_path))
    try:
        el = f.by_guid(guid)
    except RuntimeError:
        return {}
    el_type = E.get_type(el)
    material = E.get_material(el, should_skip_usage=True)
    psets = {k: {pk: pv for pk, pv in v.items() if pk != "id"} for k, v in E.get_psets(el).items()}
    attrs = {k: v for k, v in el.get_info(recursive=False).items()
             if isinstance(v, (str, int, float)) and k not in ("id",)}
    return {"guid": guid, "class": el.is_a(), "attributes": attrs,
            "type": el_type.Name if el_type else None,
            "material": getattr(material, "Name", None) or (material.is_a() if material else None),
            "psets": psets}
