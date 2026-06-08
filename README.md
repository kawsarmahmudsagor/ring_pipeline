# Ring Pipeline

Converts multi-view COCO ring annotations into a manufacturable STL file.

## Pipeline Stages

```
COCO (side + top view)
        │
        ▼
Stage 1 │ Component Extraction     [stages/s1_extract.py]
        ▼
Stage 2 │ Ring Topology Detection  [stages/s2_topology.py]
        ▼
Stage 3 │ Approximate 3D JSON      [stages/s3_approximate.py]
        ▼
Stage 4 │ Constraint Solver        [stages/s4_solver.py]
        ▼
Stage 5 │ CAD Planning Agent (LLM) [stages/s5_planner.py]
        ▼
Stage 6 │ FreeCAD Tool Execution   [stages/s6_execute.py]
        ▼
        STL
```

## Folder Structure

```
ring_pipeline/
├── pipeline.py               ← master runner  (python pipeline.py --coco ann.json)
├── config.py                 ← all tuneable constants
├── stages/
│   ├── s1_extract.py         ← COCO → hierarchical 3D JSON
│   ├── s2_topology.py        ← topology detection
│   ├── s3_approximate.py     ← dimension estimation
│   ├── s4_solver.py          ← constraint solver / gap filling
│   ├── s5_planner.py         ← Ollama LLM → CAD tool plan
│   └── s6_execute.py         ← FreeCADCmd tool execution → STL
├── cad/
│   ├── freecad_runner.py     ← subprocess wrapper for FreeCADCmd
│   ├── freecad_script.py     ← the actual FreeCAD Part API script (run inside FreeCAD)
│   └── tool_registry.py      ← maps tool names → Part API calls + parameters
├── utils/
│   ├── geometry.py           ← shared geometry helpers (circle fit, poly ops)
│   ├── schema.py             ← schema builder + validator
│   └── logger.py             ← structured stage logging
└── output/
    ├── json/                 ← intermediate JSON per stage
    ├── stl/                  ← final STL outputs
    └── logs/                 ← per-run logs
```

## Quick Start

```bash
# 1. Install Python dependencies
pip install numpy requests

# 2. Make sure Ollama is running with your chosen model
ollama pull gemma2          # or any model you prefer

# 3. Make sure FreeCADCmd is on PATH
#    Linux:   sudo apt install freecad
#    Mac:     brew install --cask freecad
#    Windows: add FreeCAD/bin to PATH

# 4. Run the full pipeline
python pipeline.py --coco _annotations.coco.json

# 5. With options
python pipeline.py \
    --coco   _annotations.coco.json \
    --side-id 0 \
    --top-id  2 \
    --model  gemma2 \
    --inner-r 8.5 \
    --stone-r 3.045 \
    --out-stl output/stl/ring.stl \
    --stop-after s5          # run only up to planning, skip FreeCAD
```

## Running Individual Stages

Each stage script can be run standalone:

```bash
python stages/s1_extract.py  --coco ann.json --out output/json/s1_components.json
python stages/s2_topology.py --in  output/json/s1_components.json --out output/json/s2_topology.json
python stages/s3_approximate.py --in output/json/s2_topology.json --out output/json/s3_approx.json
python stages/s4_solver.py   --in  output/json/s3_approx.json   --out output/json/s4_solved.json
python stages/s5_planner.py  --in  output/json/s4_solved.json   --out output/json/s5_plan.json --model gemma2
python stages/s6_execute.py  --in  output/json/s5_plan.json     --out output/stl/ring.stl
```

## Swapping the Ollama Model

```bash
python pipeline.py --coco ann.json --model llama3.1
python pipeline.py --coco ann.json --model mistral
python pipeline.py --coco ann.json --model gemma2
```

Any model name valid in your local Ollama installation works.

## FreeCAD Execution Notes

Stage 6 writes a self-contained Python script (`output/json/freecad_script.py`) and
runs it via `FreeCADCmd freecad_script.py`. The script uses only the stable
`Part` module API:

- `Part.makeCircle()`
- `Part.Wire()`
- `Part.Face()`
- `Part.Shell()`
- `Part.Solid()`
- `Part.makeCylinder()`
- `Part.makeLoft()`
- `Shape.rotate()`
- `App.Vector()`

If you prefer cadquery, replace `cad/freecad_runner.py` with a cadquery backend —
the tool registry and plan format are backend-agnostic.