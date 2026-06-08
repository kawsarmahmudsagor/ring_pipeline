#!/usr/bin/env python3
# stages/s4_solver.py
# ─────────────────────────────────────────────────────────────────────────────
# Stage 4 — Constraint Solver
#
# Reads the Stage 3 approximate_3d document and enforces all structural
# manufacturing constraints:
#
#   1. Prong height  >= stone height * PRONG_MIN_HEIGHT_FACTOR
#   2. Halo outer R  >= stone radius + HALO_MIN_MARGIN_MM
#   3. Gallery height < head height * GALLERY_MAX_HEIGHT_FACTOR
#   4. Shoulder width >= band top width * SHOULDER_MIN_WIDTH_FACTOR
#   5. Band thickness >= BAND_MIN_THICKNESS_MM
#   6. All None-valued required components get physical-prior defaults
#   7. Derived fields (outer_radius, head_height, prong tip positions) computed
#
# Emits a "solved_3d" block that Stage 5 (planner) passes directly to Ollama.
#
# Standalone:
#   python stages/s4_solver.py --in output/json/s3_approx.json \
#                              --out output/json/s4_solved.json
# ─────────────────────────────────────────────────────────────────────────────

import sys, argparse, copy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from utils.schema import load, save
from utils.logger import StageLogger
from utils.geometry import r4
from config import (
    JSON_DIR, LOG_DIR,
    INNER_R_MM, STONE_R_MM, PRONG_R_MM,
    BAND_MIN_THICKNESS_MM,
    PRONG_MIN_HEIGHT_FACTOR,
    HALO_MIN_MARGIN_MM,
    GALLERY_MAX_HEIGHT_FACTOR,
    SHOULDER_MIN_WIDTH_FACTOR,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _clamp_min(val, minimum, name, log):
    if val < minimum:
        log.warn(f"{name}: {val:.4f} → clamped to {minimum:.4f}")
        return minimum
    return val


def _require(d, key, default, name, log):
    """Return d[key] if truthy, else default with a warning."""
    v = d.get(key)
    if v is None or (isinstance(v, (int, float)) and v <= 0):
        log.warn(f"{name}.{key} missing — using prior {default}")
        return default
    return v


# ── Per-section solvers ───────────────────────────────────────────────────────

def solve_band(band: dict, log: StageLogger) -> dict:
    b = copy.deepcopy(band)
    b["inner_radius_mm"] = r4(_require(b, "inner_radius_mm", INNER_R_MM,   "band", log))
    b["thickness_mm"]    = r4(_require(b, "thickness_mm",    1.8,           "band", log))
    b["thickness_mm"]    = r4(_clamp_min(b["thickness_mm"], BAND_MIN_THICKNESS_MM,
                                         "band.thickness_mm", log))
    b["outer_radius_mm"] = r4(b["inner_radius_mm"] + b["thickness_mm"])
    log.ok(f"band  inner={b['inner_radius_mm']}  t={b['thickness_mm']}  "
           f"outer={b['outer_radius_mm']}")
    return b


def solve_center_stone(cs: dict, band: dict, log: StageLogger) -> dict:
    s = copy.deepcopy(cs)
    s["radius_mm"]   = r4(_require(s, "radius_mm",   STONE_R_MM,  "center_stone", log))
    s["diameter_mm"] = r4(s["radius_mm"] * 2)
    s["height_mm"]   = r4(_require(s, "height_mm",   STONE_R_MM,  "center_stone", log))
    # Stone sits on top of band outer surface
    stone_y = r4(band["outer_radius_mm"] + s["height_mm"] * 0.5)
    pos = s.get("position") or [0.0, stone_y, 0.0]
    pos[1] = stone_y          # always enforce Y from geometry
    s["position"] = [r4(v) for v in pos]
    log.ok(f"center_stone  r={s['radius_mm']}  h={s['height_mm']}  y={stone_y}")
    return s


def solve_prongs(prongs: dict, stone: dict, band: dict, log: StageLogger) -> dict:
    p = copy.deepcopy(prongs)
    p["count"]     = p.get("count") or 4
    p["radius_mm"] = r4(_require(p, "radius_mm", PRONG_R_MM, "prongs", log))

    min_h = r4(stone["height_mm"] * PRONG_MIN_HEIGHT_FACTOR)
    raw_h = p.get("height_mm") or 0.0
    if raw_h < min_h:
        log.warn(f"prongs.height_mm {raw_h:.3f} → enforced to {min_h:.3f}")
        p["height_mm"] = min_h
    else:
        p["height_mm"] = r4(raw_h)

    # Derive prong base Y from band outer surface
    prong_base_y = band["outer_radius_mm"]
    p["base_y_mm"] = r4(prong_base_y)
    p["tip_y_mm"]  = r4(prong_base_y + p["height_mm"])

    # Build canonical corner positions if missing or insufficient
    r_st = stone["radius_mm"]
    off  = r4(r_st + p["radius_mm"] * 0.5)
    default_positions = [
        [-off, r4(prong_base_y), -off],
        [ off, r4(prong_base_y), -off],
        [-off, r4(prong_base_y),  off],
        [ off, r4(prong_base_y),  off],
    ]
    existing = p.get("positions") or []
    if len(existing) < p["count"]:
        p["positions"] = default_positions[: p["count"]]
        log.warn(f"prong positions rebuilt ({len(existing)} → {p['count']})")
    log.ok(f"prongs  count={p['count']}  h={p['height_mm']}  tip_y={p['tip_y_mm']}")
    return p


def solve_halo(halo, stone: dict, log: StageLogger):
    if halo is None:
        return None
    h = copy.deepcopy(halo)
    min_r = r4(stone["radius_mm"] + HALO_MIN_MARGIN_MM)
    for key in ("outer_half_x_mm", "outer_half_z_mm"):
        v = h.get(key) or 0.0
        if v < min_r:
            log.warn(f"halo.{key} {v:.3f} → enforced to {min_r:.3f}")
            h[key] = min_r
        else:
            h[key] = r4(v)
    h["frame_height_mm"] = r4(_require(h, "frame_height_mm", 1.2, "halo", log))
    # Halo sits at stone girdle (equator)
    girdle_y = r4(stone["position"][1] - stone["height_mm"] * 0.1)
    pos = h.get("position") or [0.0, girdle_y, 0.0]
    pos[1] = girdle_y
    h["position"] = [r4(v) for v in pos]
    log.ok(f"halo  hx={h['outer_half_x_mm']}  hz={h['outer_half_z_mm']}  "
           f"frame_h={h['frame_height_mm']}")
    return h


def solve_gallery(gallery, stone: dict, band: dict, log: StageLogger):
    if gallery is None:
        return None
    g = copy.deepcopy(gallery)
    g["height_mm"] = r4(_require(g, "height_mm", 0.3, "gallery", log))

    # Gallery must not reach stone center
    max_h = r4(stone["height_mm"] * GALLERY_MAX_HEIGHT_FACTOR)
    if g["height_mm"] > max_h:
        log.warn(f"gallery.height_mm {g['height_mm']} → clamped to {max_h}")
        g["height_mm"] = max_h

    # Width defaults to band outer diameter
    if not g.get("width_mm"):
        g["width_mm"] = r4(band["outer_radius_mm"] * 2)

    # Y: sits between band top and prong base
    band_top_y = band["outer_radius_mm"]
    g_y = r4(band_top_y + g["height_mm"] * 0.5)
    pos = g.get("position") or [0.0, g_y, 0.0]
    pos[1] = g_y
    g["position"] = [r4(v) for v in pos]
    log.ok(f"gallery  h={g['height_mm']}  w={g['width_mm']}  y={g_y}")
    return g


def solve_bridge(bridge, band: dict, log: StageLogger):
    if bridge is None:
        return None
    b = copy.deepcopy(bridge)
    b["width_mm"]  = r4(_require(b, "width_mm",  1.0, "bridge", log))
    b["height_mm"] = r4(_require(b, "height_mm", 0.5, "bridge", log))
    pos = b.get("position") or [0.0, band["outer_radius_mm"], 0.0]
    b["position"] = [r4(v) for v in pos]
    log.ok(f"bridge  w={b['width_mm']}  h={b['height_mm']}")
    return b


def solve_shoulder(shoulder, band: dict, log: StageLogger):
    if shoulder is None:
        return None
    s = copy.deepcopy(shoulder)
    s["height_mm"] = r4(_require(s, "height_mm", 2.0, "shoulder", log))

    # Shoulder must be wider than band
    band_top_w = band.get("top_width_mm") or band["outer_radius_mm"] * 2
    min_w = r4(band_top_w * SHOULDER_MIN_WIDTH_FACTOR)
    raw_w = s.get("width_mm") or 0.0
    if raw_w < min_w:
        log.warn(f"shoulder.width_mm {raw_w:.3f} → enforced to {min_w:.3f}")
        s["width_mm"] = min_w
    else:
        s["width_mm"] = r4(raw_w)

    if not s.get("depth_mm"):
        s["depth_mm"] = r4(band["thickness_mm"] * 1.5)

    pos = s.get("position") or [0.0, band["outer_radius_mm"] + s["height_mm"] * 0.5, 0.0]
    s["position"] = [r4(v) for v in pos]
    log.ok(f"shoulder  h={s['height_mm']}  w={s['width_mm']}  d={s['depth_mm']}")
    return s


def solve_side_stones(ss, shoulder, band: dict, log: StageLogger):
    if ss is None:
        return None
    s = copy.deepcopy(ss)
    s["stone_radius_mm"]  = r4(_require(s, "stone_radius_mm", 0.55, "side_stones", log))
    s["vertical_span_mm"] = r4(_require(s, "vertical_span_mm", 2.0, "side_stones", log))

    # Stone must fit inside shoulder height
    if shoulder:
        max_span = shoulder["height_mm"] * 0.9
        if s["vertical_span_mm"] > max_span:
            log.warn(f"side_stones span {s['vertical_span_mm']} → {max_span:.3f}")
            s["vertical_span_mm"] = r4(max_span)

    # Stone radius <= shoulder height / 4
    if shoulder:
        max_r = shoulder["height_mm"] / 4.0
        if s["stone_radius_mm"] > max_r:
            log.warn(f"side_stones.stone_radius_mm {s['stone_radius_mm']} → {max_r:.3f}")
            s["stone_radius_mm"] = r4(max_r)

    s["placement"] = s.get("placement") or "band_surface"
    log.ok(f"side_stones  r={s['stone_radius_mm']}  span={s['vertical_span_mm']}")
    return s


# ── Main solver ───────────────────────────────────────────────────────────────

def solve(approx_doc: dict, log: StageLogger) -> dict:
    a3d = approx_doc["approximate_3d"]
    head  = a3d["head"]
    shank = a3d["shank"]

    solved = {"head": {}, "shank": {}}

    # Order matters: band → stone → everything else
    solved["shank"]["band"]         = solve_band(shank["band"], log)
    solved["head"]["center_stone"]  = solve_center_stone(head["center_stone"],
                                                          solved["shank"]["band"], log)
    solved["head"]["prongs"]        = solve_prongs(head["prongs"],
                                                    solved["head"]["center_stone"],
                                                    solved["shank"]["band"], log)
    solved["head"]["halo"]          = solve_halo(head.get("halo"),
                                                  solved["head"]["center_stone"], log)
    solved["head"]["gallery"]       = solve_gallery(head.get("gallery"),
                                                     solved["head"]["center_stone"],
                                                     solved["shank"]["band"], log)
    solved["head"]["bridge"]        = solve_bridge(head.get("bridge"),
                                                    solved["shank"]["band"], log)
    solved["shank"]["shoulder"]     = solve_shoulder(shank.get("shoulder"),
                                                       solved["shank"]["band"], log)
    solved["shank"]["side_stones"]  = solve_side_stones(shank.get("side_stones"),
                                                          solved["shank"].get("shoulder"),
                                                          solved["shank"]["band"], log)

    # Derived head envelope (used by planner for bounding-box checks)
    cs = solved["head"]["center_stone"]
    pr = solved["head"]["prongs"]
    solved["head"]["_head_height_mm"] = r4(pr["tip_y_mm"] - solved["shank"]["band"]["outer_radius_mm"])
    solved["head"]["_head_top_y_mm"]  = r4(pr["tip_y_mm"])

    return solved


def run(in_path: str, out_path: str, log: StageLogger = None) -> dict:
    log = log or StageLogger("s4", LOG_DIR)
    log.section("Constraint Solver")
    approx_doc = load(in_path)
    solved     = solve(approx_doc, log)

    result = {
        "ring_style":      approx_doc["ring_style"],
        "assembly_order":  approx_doc["assembly_order"],
        "constraints":     approx_doc["constraints"],
        "missing_required": approx_doc.get("missing_required", []),
        "solved_3d":       solved,
        "approximate_3d":  approx_doc["approximate_3d"],   # kept for audit
        "metadata": {
            **approx_doc.get("metadata", {}),
            "stage": "s4_solver",
        },
    }
    save(result, out_path)
    log.ok(f"written → {out_path}")
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Stage 4 — Constraint Solver")
    ap.add_argument("--in",  dest="input",  default=f"{JSON_DIR}/s3_approx.json")
    ap.add_argument("--out", dest="output", default=f"{JSON_DIR}/s4_solved.json")
    a = ap.parse_args()
    log = StageLogger("s4", LOG_DIR)
    run(a.input, a.output, log)
