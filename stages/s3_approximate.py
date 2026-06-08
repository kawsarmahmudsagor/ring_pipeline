#!/usr/bin/env python3
# stages/s3_approximate.py
# ─────────────────────────────────────────────────────────────────────────────
# Stage 3 — Approximate 3D Dimensions
#
# Reads the Stage 2 topology document.  For every present component, pulls
# the extracted measurements out of the schema and normalises them into a
# clean "approximate_3d" block:
#
#   {
#     "head": {
#       "center_stone": { "shape", "diameter_mm", "height_mm" },
#       "prongs":        { "count", "radius_mm", "height_mm", "positions" },
#       "halo":          { "outer_half_x_mm", "outer_half_z_mm", "frame_height_mm" },
#       "gallery":       { "height_mm", "width_mm" },
#       "bridge":        { "width_mm", "height_mm" }
#     },
#     "shank": {
#       "band":        { "inner_radius_mm", "thickness_mm", "top_width_mm", "bottom_width_mm" },
#       "shoulder":    { "height_mm", "width_mm", "depth_mm" },
#       "side_stones": { "stone_radius_mm", "vertical_span_mm" }
#     }
#   }
#
# Missing optional components get None.
# Missing required components get a physical prior so Stage 4 can fix them.
#
# Standalone:
#   python stages/s3_approximate.py --in output/json/s2_topology.json \
#                                   --out output/json/s3_approx.json
# ─────────────────────────────────────────────────────────────────────────────

import sys, argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from utils.schema import load, save
from utils.logger import StageLogger
from utils.geometry import r4
from config import JSON_DIR, LOG_DIR, INNER_R_MM, STONE_R_MM, PRONG_R_MM


def _get(d: dict, *keys, default=None):
    """Safe nested get."""
    for k in keys:
        if not isinstance(d, dict):
            return default
        d = d.get(k, None)
        if d is None:
            return default
    return d


def build_approximate(topo_doc: dict, log: StageLogger) -> dict:
    schema   = topo_doc["schema"]
    head     = schema["head"]
    shank    = schema["shank"]
    topology = topo_doc["ring_style"]
    log.info(f"topology: {topology}")

    approx = {"head": {}, "shank": {}}

    # ── head.center_stone ─────────────────────────────────────────────────
    cs = head.get("center_stone") or {}
    approx["head"]["center_stone"] = {
        "shape":       cs.get("shape", "round"),
        "diameter_mm": r4((cs.get("half_x_mm") or STONE_R_MM) * 2),
        "height_mm":   r4(cs.get("height_mm") or STONE_R_MM),
        "radius_mm":   r4(cs.get("radius_mm") or STONE_R_MM),
        "position":    cs.get("position", [0.0, INNER_R_MM + 2.0 + STONE_R_MM, 0.0]),
        "confidence":  _get(cs, "source", "confidence", default=0.4),
    }
    log.ok(f"center_stone  d={approx['head']['center_stone']['diameter_mm']:.2f}mm"
           f"  h={approx['head']['center_stone']['height_mm']:.2f}mm")

    # ── head.prongs ───────────────────────────────────────────────────────
    pr = head.get("prongs") or {}
    approx["head"]["prongs"] = {
        "count":     pr.get("count", 4),
        "radius_mm": r4(pr.get("radius_mm") or PRONG_R_MM),
        "height_mm": r4(pr.get("height_mm") or approx["head"]["center_stone"]["height_mm"] * 1.1),
        "positions": pr.get("positions", []),
        "confidence": _get(pr, "source", "confidence", default=0.4),
    }
    log.ok(f"prongs  count={approx['head']['prongs']['count']}"
           f"  r={approx['head']['prongs']['radius_mm']:.3f}mm")

    # ── head.halo ─────────────────────────────────────────────────────────
    hl = head.get("halo")
    if hl:
        approx["head"]["halo"] = {
            "outer_half_x_mm":  r4(hl.get("half_x_mm") or
                                   approx["head"]["center_stone"]["radius_mm"] + 1.2),
            "outer_half_z_mm":  r4(hl.get("half_z_mm") or
                                   approx["head"]["center_stone"]["radius_mm"] + 1.2),
            "frame_height_mm":  r4(hl.get("frame_height_mm") or 1.2),
            "position":         hl.get("position", [0.0, 0.0, 0.0]),
            "confidence":       _get(hl, "source", "confidence", default=0.4),
        }
        log.ok(f"halo  hx={approx['head']['halo']['outer_half_x_mm']:.2f}")
    else:
        approx["head"]["halo"] = None

    # ── head.gallery ──────────────────────────────────────────────────────
    gl = head.get("gallery")
    if gl:
        approx["head"]["gallery"] = {
            "height_mm":  r4(gl.get("height_mm") or 0.3),
            "width_mm":   gl.get("width_mm"),      # may be None if inferred
            "position":   gl.get("position", [0.0, 0.0, 0.0]),
            "connects_to_head": gl.get("connects_to_head", True),
            "connects_to_band": gl.get("connects_to_band", True),
            "confidence": _get(gl, "source", "confidence", default=0.4),
        }
        log.ok(f"gallery  h={approx['head']['gallery']['height_mm']:.2f}mm")
    else:
        approx["head"]["gallery"] = None

    # ── head.bridge ───────────────────────────────────────────────────────
    br = head.get("bridge")
    if br:
        approx["head"]["bridge"] = {
            "width_mm":  r4(br.get("width_mm") or 1.0),
            "height_mm": r4(br.get("height_mm") or 0.5),
            "position":  br.get("position", [0.0, 0.0, 0.0]),
            "confidence": _get(br, "source", "confidence", default=0.4),
        }
        log.ok(f"bridge  w={approx['head']['bridge']['width_mm']:.2f}mm")
    else:
        approx["head"]["bridge"] = None

    # ── shank.band ────────────────────────────────────────────────────────
    bd = shank.get("band") or {}
    approx["shank"]["band"] = {
        "inner_radius_mm":  r4(bd.get("inner_radius_mm") or INNER_R_MM),
        "thickness_mm":     r4(bd.get("thickness_mm") or 1.8),
        "outer_radius_mm":  r4(bd.get("outer_radius_mm") or INNER_R_MM + 1.8),
        "top_width_mm":     bd.get("top_width_mm"),
        "bottom_width_mm":  bd.get("bottom_width_mm"),
        "confidence":       _get(bd, "source", "confidence", default=0.4),
    }
    log.ok(f"band  inner_r={approx['shank']['band']['inner_radius_mm']:.2f}  "
           f"t={approx['shank']['band']['thickness_mm']:.2f}mm")

    # ── shank.shoulder ────────────────────────────────────────────────────
    sh = shank.get("shoulder")
    if sh:
        approx["shank"]["shoulder"] = {
            "height_mm":  r4(sh.get("height_mm") or 2.0),
            "width_mm":   r4((sh.get("left", {}).get("width_mm") or
                              sh.get("right", {}).get("width_mm") or 4.0)),
            "depth_mm":   sh.get("depth_mm"),
            "position":   sh.get("position", [0.0, 0.0, 0.0]),
            "left":       sh.get("left"),
            "right":      sh.get("right"),
            "confidence": _get(sh, "source", "confidence", default=0.4),
        }
        log.ok(f"shoulder  h={approx['shank']['shoulder']['height_mm']:.2f}mm"
               f"  w={approx['shank']['shoulder']['width_mm']:.2f}mm")
    else:
        approx["shank"]["shoulder"] = None

    # ── shank.side_stones ─────────────────────────────────────────────────
    ss = shank.get("side_stones")
    if ss:
        approx["shank"]["side_stones"] = {
            "stone_radius_mm":  r4(ss.get("stone_radius_mm") or 0.55),
            "vertical_span_mm": r4(ss.get("vertical_span_mm") or 2.0),
            "placement":        ss.get("placement", "band_surface"),
            "confidence":       _get(ss, "source", "confidence", default=0.4),
        }
        log.ok(f"side_stones  r={approx['shank']['side_stones']['stone_radius_mm']:.2f}mm")
    else:
        approx["shank"]["side_stones"] = None

    return approx


def run(in_path: str, out_path: str, log: StageLogger = None) -> dict:
    log = log or StageLogger("s3", LOG_DIR)
    log.section("Approximate 3D Dimensions")
    topo_doc = load(in_path)
    approx   = build_approximate(topo_doc, log)

    result = {
        "ring_style":      topo_doc["ring_style"],
        "assembly_order":  topo_doc["assembly_order"],
        "constraints":     topo_doc["constraints"],
        "missing_required": topo_doc["missing_required"],
        "approximate_3d":  approx,
        "metadata": {
            **topo_doc.get("metadata", {}),
            "stage": "s3_approximate",
        },
    }
    save(result, out_path)
    log.ok(f"written → {out_path}")
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Stage 3 — Approximate 3D Dimensions")
    ap.add_argument("--in",  dest="input",  default=f"{JSON_DIR}/s2_topology.json")
    ap.add_argument("--out", dest="output", default=f"{JSON_DIR}/s3_approx.json")
    a = ap.parse_args()
    log = StageLogger("s3", LOG_DIR)
    run(a.input, a.output, log)