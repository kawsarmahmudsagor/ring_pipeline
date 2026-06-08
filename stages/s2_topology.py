#!/usr/bin/env python3
# stages/s2_topology.py
# ─────────────────────────────────────────────────────────────────────────────
# Stage 2 — Ring Topology Detection
#
# Reads the Stage 1 hierarchical schema and emits a topology document:
#   - ring_style  (solitaire / halo_ring / cathedral / pave_shoulder / …)
#   - component_presence  (which parts exist)
#   - structural_constraints  (what rules apply to this style)
#   - missing_components  (what will need to be inferred in Stage 4)
#
# This document feeds Stage 3 (dimension estimation) and Stage 4 (solver).
#
# Standalone:
#   python stages/s2_topology.py --in output/json/s1_components.json \
#                                --out output/json/s2_topology.json
# ─────────────────────────────────────────────────────────────────────────────

import sys, argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from utils.schema import load, save, detect_topology, presence
from utils.logger import StageLogger
from config import JSON_DIR, LOG_DIR


# ── Constraint library ────────────────────────────────────────────────────────
# Each topology maps to a list of constraint descriptors.
# These are used by Stage 4 (solver) to fill missing values.

TOPOLOGY_CONSTRAINTS = {
    "solitaire": [
        {"rule": "prong_height >= center_stone_height * 1.05",
         "fix":  "set prong height to stone height * 1.05"},
        {"rule": "band connects directly to head (no gallery required)",
         "fix":  "connect band top to head base"},
    ],
    "halo_ring": [
        {"rule": "halo.outer_radius > center_stone.radius + 0.8",
         "fix":  "set halo outer radius to stone radius + 1.2"},
        {"rule": "prong_height >= center_stone_height * 1.05",
         "fix":  "set prong height to stone height * 1.05"},
        {"rule": "halo sits at stone girdle height",
         "fix":  "set halo Y to stone Y - stone_height * 0.1"},
    ],
    "cathedral": [
        {"rule": "gallery_height < head_height * 0.85",
         "fix":  "clamp gallery height to head height * 0.7"},
        {"rule": "gallery connects band top to prong base",
         "fix":  "derive gallery from outer_r to prong_y span"},
        {"rule": "shoulder_width >= band_top_width * 1.05",
         "fix":  "set shoulder width to band_top_width * 1.2"},
        {"rule": "shoulder connects band to head base",
         "fix":  "set shoulder Y range from outer_r to head base"},
        {"rule": "prong_height >= center_stone_height * 1.05",
         "fix":  "set prong height to stone height * 1.05"},
    ],
    "pave_shoulder": [
        {"rule": "side_stones lie on shoulder surface",
         "fix":  "clamp side_stone Y to shoulder Y range"},
        {"rule": "side_stone radius <= shoulder height / 4",
         "fix":  "reduce stone radius to fit"},
        {"rule": "prong_height >= center_stone_height * 1.05",
         "fix":  "set prong height to stone height * 1.05"},
    ],
    "tapered_solitaire": [
        {"rule": "shoulder tapers from head width to band width",
         "fix":  "interpolate shoulder width from head to band"},
        {"rule": "prong_height >= center_stone_height * 1.05",
         "fix":  "set prong height to stone height * 1.05"},
    ],
}

# Always-required components regardless of topology
ALWAYS_REQUIRED = ["center_stone", "prongs", "band"]

# Per-topology required components
TOPOLOGY_REQUIRED = {
    "solitaire":         [],
    "halo_ring":         ["halo"],
    "cathedral":         ["gallery", "shoulder"],
    "pave_shoulder":     ["shoulder", "side_stones"],
    "tapered_solitaire": ["shoulder"],
}

# Assembly order — the sequence FreeCAD should build components in
ASSEMBLY_ORDER = {
    "solitaire":         ["band", "prongs", "center_stone"],
    "halo_ring":         ["band", "prongs", "halo", "center_stone"],
    "cathedral":         ["band", "gallery", "shoulder", "prongs", "center_stone"],
    "pave_shoulder":     ["band", "shoulder", "side_stones", "prongs", "center_stone"],
    "tapered_solitaire": ["band", "shoulder", "prongs", "center_stone"],
}


def analyse(schema: dict, log: StageLogger) -> dict:
    topology = detect_topology(schema)
    pres = presence(schema)
    log.info(f"topology detected: {topology}")

    # Flatten presence into single dict
    flat_pres = {}
    for section in pres.values():
        flat_pres.update(section)

    # What is missing that this topology needs?
    required = ALWAYS_REQUIRED + TOPOLOGY_REQUIRED.get(topology, [])
    missing  = [c for c in required if not flat_pres.get(c, False)]
    optional_missing = [
        k for k, v in flat_pres.items()
        if not v and k not in required
    ]

    if missing:
        log.warn(f"missing required components: {missing}")
    else:
        log.ok("all required components present")

    constraints = TOPOLOGY_CONSTRAINTS.get(topology, [])

    result = {
        "ring_style":         topology,
        "component_presence": pres,
        "components_flat":    flat_pres,
        "required":           required,
        "missing_required":   missing,
        "optional_missing":   optional_missing,
        "constraints":        constraints,
        "assembly_order":     ASSEMBLY_ORDER.get(topology, []),
        "metadata": {
            **schema.get("metadata", {}),
            "stage": "s2_topology",
        },
        # carry the full schema forward so downstream stages have geometry
        "schema": schema,
    }
    return result


def run(in_path: str, out_path: str, log: StageLogger = None) -> dict:
    log = log or StageLogger("s2", LOG_DIR)
    log.section("Topology Detection")
    schema = load(in_path)
    result = analyse(schema, log)
    save(result, out_path)
    log.ok(f"written → {out_path}")
    log.info(f"assembly order: {result['assembly_order']}")
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Stage 2 — Ring Topology Detection")
    ap.add_argument("--in",  dest="input",  default=f"{JSON_DIR}/s1_components.json")
    ap.add_argument("--out", dest="output", default=f"{JSON_DIR}/s2_topology.json")
    a = ap.parse_args()
    log = StageLogger("s2", LOG_DIR)
    run(a.input, a.output, log)