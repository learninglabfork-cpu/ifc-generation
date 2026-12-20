# ifc-generation

Generate IFC deliverables **directly from minimum design data**, without modelling in authoring software, and check every output automatically against a per-stage **IDS** (Information Delivery Specification).

```
design brief (JSON, 4 required values) → validate → IfcOpenShell rules → IFC4 / IFC4X3 → schema + IDS check
```

## Quick start

Use a virtual environment (Python ≥ 3.10):

```bash
pip install -e ".[dev]"
```

If `odfpy` (an optional dependency of `ifctester`) fails to build, which happens with Debian's system setuptools, install the rest and skip it:

```bash
pip install ifcopenshell pydantic shapely numpy xmlschema pytest && pip install --no-deps ifctester -e .
```

```bash
ifcgen generate examples/office_developed.json -o out/office_developed.ifc
```

```bash
pytest
```

Output (abridged):

```
wrote out/office_developed.ifc
{ "stage": "developed", "gross_floor_area": 6048.0, "walls": 36, "slabs": 7, "windows": 378, "achieved_wwr": 0.394, ... }
[PASS] IFC schema and EXPRESS rules (0 issues)
[PASS] Exactly one building with planning data (6/6 checks)
[PASS] Walls have a material and base quantities (216/216 checks)
[PASS] Windows fill an opening in a wall, sit in a storey and have overall dimensions (2268/2268 checks)
...
```

Other commands:

```bash
ifcgen generate examples/office_feasibility.json --stage concept
```

```bash
ifcgen check some_model.ifc --stage developed
```

```bash
ifcgen schema > specs/design-brief.schema.json
```

```bash
python scripts/build_ids.py
```

`check` works on any IFC file, including exports from authoring tools. `schema` exports the brief's JSON Schema for front-ends. `build_ids.py` regenerates `specs/ids/*.ids` after you change the requirements.

## Project setup documents

1. [Strategy and feasibility](docs/01-strategy-and-feasibility.md): why direct generation, where it fits, risks, decision gates
2. [Use cases by stage](docs/02-use-cases-by-stage.md): inputs, IFC content, LOIN and IDS per lifecycle stage
3. [Direct generation workflow](docs/03-direct-generation-workflow.md): architecture, determinism and GUIDs, MVD vs IDS, how to extend
4. [Minimum input data](docs/04-minimum-input-data.md): required fields, defaults, derivation rules, validation

## Layout

```
src/ifcgen/inputs.py      DesignBrief: minimum input + validation
src/ifcgen/generator.py   brief → IFC (spatial structure, spaces, walls, slabs, openings, windows, types, materials, qtos)
src/ifcgen/validate.py    IFC schema/EXPRESS validation + IDS check
src/ifcgen/cli.py         ifcgen generate | check | schema
scripts/build_ids.py      single source for the cumulative per-stage IDS
specs/ids/                1-feasibility.ids, 2-concept.ids, 3-developed.ids (IDS 1.0)
specs/design-brief.schema.json
examples/                 sample briefs
tests/                    end-to-end tests (both schemas, all stages, negative cases)
```
