#!/usr/bin/env python3
# stages/s4b_validate.py
# ─────────────────────────────────────────────────────────────────────────────
# Stage 4b — Annotation-Anchored Validator
#
# Purpose
# -------
# The constraint solver (S4) can drift solved dimensions far from what the
# annotation image actually shows.  This stage re-reads the raw COCO file,
# converts every relevant bounding-box back to mm using the same scale
# factors recorded in the S1 metadata, and clips each solved value to a
# configurable tolerance band around the annotation measurement.
#
# For each clipped value we record:
#   solved_3d[component][field]              ← clamped value (in-place)
#   validation["clips"][component.field]     ← { annot_mm, solved_mm, clipped_mm, ratio }
#
# Components validated
# --------------------
#   shank.band          → inner_radius_mm, thickness_mm, top_width_mm, bottom_width_mm
#   head.center_stone   → radius_mm, height_mm
#   head.prongs         → count, radius_mm, height_mm, spread (XZ offset)
#   head.halo           → outer_half_x_mm, outer_half_z_mm, frame_height_mm
#   head.gallery        → height_mm, width_mm
#   shank.shoulder      → height_mm, width_mm
#   shank.side_stones   → vertical_span_mm, stone_radius_mm
#
# Additionally the shank/prong *shape hints* are derived here and attached
# to solved_3d so that the FreeCAD functions can produce per-ring geometry:
#
#   shank.band._shape_hints:
#       profile          "comfort"  | "flat" | "knife"   (from taper ratio)
#       taper_ratio      top_width / bottom_width         (from annotation)
#       num_profile_pts  24 | 32 | 48                    (from band circumference)
#       t_side_frac      0.15–0.45                        (inner-edge blend fraction)
#
#   head.prongs._shape_hints:
#       style            "cathedral" | "tulip" | "claw" | "round"
#       taper            base-to-tip taper factor 0.5–1.0
#       flare_angle_deg  outward lean of prong tip (from annotation prong bbox aspect)
#       spread_mm        XZ distance from stone centre to prong centre
#
# Standalone:
#   python stages/s4b_validate.py \
#       --in    output/json/s4_solved.json \
#       --coco  _annotations.coco.json \
#       --out   output/json/s4b_validated.json
# ─────────────────────────────────────────────────────────────────────────────

import sys, json, math, argparse, copy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from utils.schema import load, save
from utils.logger import StageLogger
from utils.geometry import r4, poly_pts, poly_bbox, poly_centroid, hull_bbox, fit_circle_robust
from config import (
    JSON_DIR, LOG_DIR,
    INNER_R_MM, PRONG_R_MM,
    CONFIDENCE_MEASURED_THRESHOLD,
)

# ── Tolerance constants ────────────────────────────────────────────────────────
# A solved value is allowed to differ from the annotation by at most this
# fraction (symmetric).  Values outside the band are clamped to its edge.
# Set to a large number (e.g. 99) to effectively disable a check.

TOL = {
    "band_inner_r":       0.15,   # ±15 % of annotation void radius
    "band_thickness":     0.30,   # ±30 %  (annotation outer − void, noisy)
    "band_top_width":     0.25,
    "band_bot_width":     0.25,
    "stone_radius":       0.15,
    "stone_height":       0.25,
    "prong_radius":       0.40,   # prong bbox is very small → noisy
    "prong_height":       0.35,
    "prong_spread":       0.25,
    "halo_half_x":        0.20,
    "halo_half_z":        0.20,
    "halo_frame_h":       0.40,
    "gallery_height":     0.40,
    "gallery_width":      0.30,
    "shoulder_height":    0.30,
    "shoulder_width":     0.25,
    "sidestone_span":     0.35,
    "sidestone_r":        0.50,
}

# Shape-hint thresholds
COMFORT_TAPER_MIN   = 1.10   # top_width / bot_width > this → comfort/tapered
KNIFE_TAPER_MAX     = 0.92   # ratio < this → knife-edge profile
CATHEDRAL_H_RATIO   = 0.55   # prong_height / stone_height > this → cathedral style
TULIP_SPREAD_FACTOR = 1.20   # spread_mm / stone_radius > this + cathedral → tulip
CLAW_ASPECT_MIN     = 2.5    # prong bbox height/width > this → claw style


# ── COCO helpers ──────────────────────────────────────────────────────────────

def _index_coco(coco):
    cats = {c["id"]: c["name"] for c in coco["categories"]}
    ann_by_img = {}
    for a in coco["annotations"]:
        ann_by_img.setdefault(a["image_id"], []).append(a)
    return cats, ann_by_img


def _anns_for(ann_by_img, cats, img_id, name):
    return [a for a in ann_by_img.get(img_id, [])
            if cats.get(a["category_id"], "").lower() == name.lower()]


def _first_seg(a):
    return a["segmentation"][0]


# ── Clip helper ───────────────────────────────────────────────────────────────

def _clip(solved_val: float, annot_mm: float, tol: float,
          label: str, clips: dict, log: StageLogger) -> float:
    """
    Return solved_val clamped to [annot*(1-tol), annot*(1+tol)].
    Records the operation in clips if clamping occurred.
    """
    if annot_mm is None or annot_mm <= 0:
        return solved_val                           # no annotation → no clip
    lo = annot_mm * (1.0 - tol)
    hi = annot_mm * (1.0 + tol)
    clipped = max(lo, min(hi, float(solved_val)))
    entry = {
        "annot_mm":   r4(annot_mm),
        "solved_mm":  r4(solved_val),
        "clipped_mm": r4(clipped),
        "ratio":      r4(solved_val / annot_mm if annot_mm else 0),
        "clamped":    abs(clipped - float(solved_val)) > 1e-4,
    }
    clips[label] = entry
    if entry["clamped"]:
        log.warn(f"clip {label}: {solved_val:.3f} → {clipped:.3f}  "
                 f"(annot={annot_mm:.3f}, tol±{tol*100:.0f}%)")
    else:
        log.info(f"ok   {label}: {solved_val:.3f}  (annot={annot_mm:.3f})")
    return r4(clipped)


# ── Per-component validators ───────────────────────────────────────────────────

def validate_band(solved_band: dict,
                  void_ann, outer_anns, band_top_anns,
                  scale_s: float, scale_t: float, inner_r: float,
                  clips: dict, log: StageLogger) -> dict:
    b = copy.deepcopy(solved_band)

    # ── inner_radius from void circle fit ─────────────────────────────────────
    if void_ann:
        vpts   = poly_pts(_first_seg(void_ann))
        cx, cy, R_px, _ = fit_circle_robust(vpts)
        annot_inner_r = R_px * scale_s
        b["inner_radius_mm"] = _clip(
            b["inner_radius_mm"], annot_inner_r,
            TOL["band_inner_r"], "band.inner_radius_mm", clips, log)
        # Recompute outer from clamped inner + clamped thickness (below)
        annot_inner_r_mm = annot_inner_r
    else:
        annot_inner_r_mm = None

    # ── thickness from outer annotation minus void ────────────────────────────
    annot_thick = None
    if void_ann and outer_anns:
        void_ymax   = poly_pts(_first_seg(void_ann))[:, 1].max()
        outer_ymax  = max(poly_pts(_first_seg(a))[:, 1].max() for a in outer_anns)
        annot_thick = max((outer_ymax - void_ymax) * scale_s, 0.3)
    if annot_thick:
        b["thickness_mm"] = _clip(
            b["thickness_mm"], annot_thick,
            TOL["band_thickness"], "band.thickness_mm", clips, log)
    b["outer_radius_mm"] = r4(b["inner_radius_mm"] + b["thickness_mm"])

    # ── band widths from top-view band annotation ─────────────────────────────
    annot_top_w = annot_bot_w = None
    if band_top_anns:
        bx0, by0, bx1, by1 = hull_bbox([_first_seg(a) for a in band_top_anns])
        annot_top_w = (bx1 - bx0) * scale_t   # width across finger (X)
        annot_bot_w = (by1 - by0) * scale_t   # depth along finger (Z)

    if annot_top_w and b.get("top_width_mm"):
        b["top_width_mm"] = _clip(
            b["top_width_mm"], annot_top_w,
            TOL["band_top_width"], "band.top_width_mm", clips, log)
    elif annot_top_w and not b.get("top_width_mm"):
        b["top_width_mm"] = r4(annot_top_w)

    if annot_bot_w and b.get("bottom_width_mm"):
        b["bottom_width_mm"] = _clip(
            b["bottom_width_mm"], annot_bot_w,
            TOL["band_bot_width"], "band.bottom_width_mm", clips, log)
    elif annot_bot_w and not b.get("bottom_width_mm"):
        b["bottom_width_mm"] = r4(annot_bot_w)

    # ── Shape hints ───────────────────────────────────────────────────────────
    top_w = b.get("top_width_mm") or b["thickness_mm"] * 3.0
    bot_w = b.get("bottom_width_mm") or top_w
    taper = top_w / bot_w if bot_w > 0 else 1.0

    if taper > COMFORT_TAPER_MIN:
        profile = "comfort"
    elif taper < KNIFE_TAPER_MAX:
        profile = "knife"
    else:
        profile = "flat"

    # Number of loft cross-sections: scale with circumference so larger rings
    # are still smooth.
    circumference = 2.0 * math.pi * b["inner_radius_mm"]
    num_pts = 24 if circumference < 55 else (32 if circumference < 65 else 48)

    # Inner-edge blend fraction: more blended for thicker bands
    t_side_frac = max(0.15, min(0.45, 0.25 + (b["thickness_mm"] - 1.5) * 0.04))

    b["_shape_hints"] = {
        "profile":         profile,
        "taper_ratio":     r4(taper),
        "num_profile_pts": num_pts,
        "t_side_frac":     r4(t_side_frac),
        "annot_top_w_mm":  r4(annot_top_w) if annot_top_w else None,
        "annot_bot_w_mm":  r4(annot_bot_w) if annot_bot_w else None,
    }
    log.ok(f"band shape_hints: profile={profile} taper={taper:.3f} "
           f"num_pts={num_pts} t_side_frac={t_side_frac:.3f}")
    return b


def validate_stone(solved_stone: dict,
                   stone_side_anns, stone_top_anns,
                   scale_s: float, scale_t: float,
                   clips: dict, log: StageLogger) -> dict:
    s = copy.deepcopy(solved_stone)

    annot_r = annot_h = None
    if stone_side_anns:
        x0, y0, x1, y1 = hull_bbox([_first_seg(a) for a in stone_side_anns])
        annot_h = (y1 - y0) * scale_s
        annot_r = (x1 - x0) * scale_s / 2.0
    if stone_top_anns:
        x0, y0, x1, y1 = hull_bbox([_first_seg(a) for a in stone_top_anns])
        annot_r = max(annot_r or 0, ((x1 - x0) + (y1 - y0)) / 4.0 * scale_t)

    if annot_r:
        s["radius_mm"] = _clip(
            s["radius_mm"], annot_r,
            TOL["stone_radius"], "center_stone.radius_mm", clips, log)
        s["diameter_mm"] = r4(s["radius_mm"] * 2)
    if annot_h:
        s["height_mm"] = _clip(
            s["height_mm"], annot_h,
            TOL["stone_height"], "center_stone.height_mm", clips, log)
    return s


def validate_prongs(solved_prongs: dict,
                    prong_side_anns, prong_top_anns,
                    stone: dict, band: dict,
                    scale_s: float, scale_t: float,
                    clips: dict, log: StageLogger) -> dict:
    p = copy.deepcopy(solved_prongs)

    # ── Annotation-derived prong dims ─────────────────────────────────────────
    annot_r = annot_h = None
    prong_aspect = 1.0   # height / width of individual prong bbox (side view)

    if prong_side_anns:
        # Aggregate all prong side bboxes
        all_widths  = []
        all_heights = []
        for a in prong_side_anns:
            x0, y0, x1, y1 = poly_bbox(_first_seg(a))
            w = (x1 - x0) * scale_s
            h = (y1 - y0) * scale_s
            all_widths.append(w)
            all_heights.append(h)
        annot_r = r4(sum(all_widths)  / len(all_widths) / 2.0)
        annot_h = r4(sum(all_heights) / len(all_heights))
        if all_widths:
            prong_aspect = (sum(all_heights) / len(all_heights)) / \
                           (sum(all_widths)  / len(all_widths) + 1e-6)

    if annot_r:
        p["radius_mm"] = _clip(
            p["radius_mm"], annot_r,
            TOL["prong_radius"], "prongs.radius_mm", clips, log)
    if annot_h:
        p["height_mm"] = _clip(
            p["height_mm"], annot_h,
            TOL["prong_height"], "prongs.height_mm", clips, log)

    # ── Prong count from top-view ─────────────────────────────────────────────
    if prong_top_anns:
        p["count"] = len(prong_top_anns)

    # ── Prong spread (XZ distance from stone centre) ──────────────────────────
    stone_r = stone.get("radius_mm", 3.0)
    annot_spread = None
    if prong_top_anns:
        stone_cx = stone.get("position", [0, 0, 0])[0]
        stone_cz = stone.get("position", [0, 0, 0])[2]
        offsets = []
        for a in prong_top_anns:
            pcx, pcz = poly_centroid(_first_seg(a))
            dx = (pcx - stone_cx) * scale_t
            dz = (pcz - stone_cz) * scale_t
            offsets.append(math.hypot(dx, dz))
        if offsets:
            annot_spread = r4(sum(offsets) / len(offsets))

    if annot_spread:
        # The solved positions encode the spread implicitly; check first pos
        current_spread = 0.0
        if p.get("positions"):
            pos0 = p["positions"][0]
            current_spread = math.hypot(float(pos0[0]), float(pos0[2]))
        new_spread = _clip(
            current_spread, annot_spread,
            TOL["prong_spread"], "prongs.spread_mm", clips, log)
        p["_spread_mm"] = r4(new_spread)
        # Rebuild canonical positions using validated spread
        base_y = band["outer_radius_mm"]
        half   = new_spread / math.sqrt(2)
        p["positions"] = [
            [r4(-half), r4(base_y), r4(-half)],
            [r4( half), r4(base_y), r4(-half)],
            [r4(-half), r4(base_y), r4( half)],
            [r4( half), r4(base_y), r4( half)],
        ][:p["count"]]
        p["base_y_mm"] = r4(base_y)
        p["tip_y_mm"]  = r4(base_y + p["height_mm"])

    # ── Shape hints ───────────────────────────────────────────────────────────
    h_ratio = p["height_mm"] / max(stone.get("height_mm", 1.0), 1e-6)
    spread_r = (p.get("_spread_mm", stone_r * 1.2)) / max(stone_r, 1e-6)

    if prong_aspect >= CLAW_ASPECT_MIN:
        style = "claw"
        taper = 0.55
        flare = 12.0
    elif h_ratio > CATHEDRAL_H_RATIO and spread_r > TULIP_SPREAD_FACTOR:
        style = "tulip"
        taper = 0.65
        flare = 8.0
    elif h_ratio > CATHEDRAL_H_RATIO:
        style = "cathedral"
        taper = 0.70
        flare = 5.0
    else:
        style = "round"
        taper = 0.85
        flare = 3.0

    p["_shape_hints"] = {
        "style":           style,
        "taper":           r4(taper),
        "flare_angle_deg": r4(flare),
        "h_ratio":         r4(h_ratio),
        "spread_ratio":    r4(spread_r),
        "prong_aspect":    r4(prong_aspect),
    }
    log.ok(f"prongs shape_hints: style={style} taper={taper:.2f} "
           f"flare={flare}° h_ratio={h_ratio:.2f}")
    return p


def validate_halo(solved_halo,
                  halo_side_anns, halo_top_anns,
                  scale_s: float, scale_t: float,
                  clips: dict, log: StageLogger):
    if solved_halo is None:
        return None
    h = copy.deepcopy(solved_halo)

    annot_hx = annot_hz = annot_fh = None
    if halo_top_anns:
        x0, y0, x1, y1 = hull_bbox([_first_seg(a) for a in halo_top_anns])
        annot_hx = (x1 - x0) / 2.0 * scale_t
        annot_hz = (y1 - y0) / 2.0 * scale_t
    if halo_side_anns:
        sx0, sy0, sx1, sy1 = hull_bbox([_first_seg(a) for a in halo_side_anns])
        annot_fh = abs(sy1 - sy0) * scale_s

    for key, annot, tol_key in [
        ("outer_half_x_mm", annot_hx, "halo_half_x"),
        ("outer_half_z_mm", annot_hz, "halo_half_z"),
        ("frame_height_mm", annot_fh, "halo_frame_h"),
    ]:
        if annot and h.get(key):
            h[key] = _clip(h[key], annot, TOL[tol_key],
                           f"halo.{key}", clips, log)
    return h


def validate_gallery(solved_gallery,
                     gallery_side_anns,
                     scale_s: float,
                     clips: dict, log: StageLogger):
    if solved_gallery is None:
        return None
    g = copy.deepcopy(solved_gallery)

    if gallery_side_anns:
        gx0, gy0, gx1, gy1 = hull_bbox([_first_seg(a) for a in gallery_side_anns])
        annot_h = abs(gy1 - gy0) * scale_s
        annot_w = abs(gx1 - gx0) * scale_s
        if g.get("height_mm"):
            g["height_mm"] = _clip(g["height_mm"], annot_h,
                                   TOL["gallery_height"], "gallery.height_mm",
                                   clips, log)
        if g.get("width_mm"):
            g["width_mm"] = _clip(g["width_mm"], annot_w,
                                  TOL["gallery_width"], "gallery.width_mm",
                                  clips, log)
    return g


def validate_shoulder(solved_shoulder,
                      shoulder_side_anns,
                      scale_s: float,
                      clips: dict, log: StageLogger):
    if solved_shoulder is None:
        return None
    s = copy.deepcopy(solved_shoulder)

    if shoulder_side_anns:
        sx0, sy0, sx1, sy1 = hull_bbox([_first_seg(a) for a in shoulder_side_anns])
        annot_h = abs(sy1 - sy0) * scale_s
        annot_w = abs(sx1 - sx0) * scale_s
        if s.get("height_mm"):
            s["height_mm"] = _clip(s["height_mm"], annot_h,
                                   TOL["shoulder_height"], "shoulder.height_mm",
                                   clips, log)
        if s.get("width_mm"):
            s["width_mm"] = _clip(s["width_mm"], annot_w,
                                  TOL["shoulder_width"], "shoulder.width_mm",
                                  clips, log)
    return s


def validate_side_stones(solved_ss,
                         ss_side_anns,
                         scale_s: float,
                         clips: dict, log: StageLogger):
    if solved_ss is None:
        return None
    ss = copy.deepcopy(solved_ss)

    if ss_side_anns:
        _, sy0, _, sy1 = hull_bbox([_first_seg(a) for a in ss_side_anns])
        annot_span = abs(sy1 - sy0) * scale_s
        if ss.get("vertical_span_mm"):
            ss["vertical_span_mm"] = _clip(
                ss["vertical_span_mm"], annot_span,
                TOL["sidestone_span"], "side_stones.vertical_span_mm",
                clips, log)
    return ss


# ── Main validator ─────────────────────────────────────────────────────────────

def validate(solved_doc: dict, coco_path: str, log: StageLogger) -> dict:
    """
    Return a copy of solved_doc with:
      - solved_3d fields clipped to annotation tolerance bands
      - _shape_hints injected into band and prongs
      - a top-level "validation" block with all clip records
    """
    coco       = json.load(open(coco_path, encoding="utf-8"))
    cats, ann_by_img = _index_coco(coco)

    meta       = solved_doc.get("metadata", {})
    side_id    = meta.get("side_view_id")
    top_id     = meta.get("top_view_id")
    scale_s    = meta.get("scale_side_mm_per_px", 0.0)
    scale_t    = meta.get("scale_top_mm_per_px",  0.0)
    inner_r    = meta.get("inner_radius_mm", INNER_R_MM)

    if not scale_s or not scale_t:
        log.warn("Scale factors missing from metadata — validation skipped.")
        return solved_doc

    def _side(name): return _anns_for(ann_by_img, cats, side_id, name)
    def _top(name):  return _anns_for(ann_by_img, cats, top_id,  name)

    solved   = copy.deepcopy(solved_doc["solved_3d"])
    clips    = {}

    log.section("Band")
    outer_anns   = _side("Full Ring") or _side("band") or _side("shank")
    band_top     = _top("band") or _top("shank")
    void_ann     = (_side("Void") or [None])[0]
    solved["shank"]["band"] = validate_band(
        solved["shank"]["band"],
        void_ann, outer_anns, band_top,
        scale_s, scale_t, inner_r,
        clips, log)

    log.section("Center Stone")
    solved["head"]["center_stone"] = validate_stone(
        solved["head"]["center_stone"],
        _side("center_stone"), _top("center_stone"),
        scale_s, scale_t, clips, log)

    log.section("Prongs")
    solved["head"]["prongs"] = validate_prongs(
        solved["head"]["prongs"],
        _side("Prong"), _top("Prong"),
        solved["head"]["center_stone"],
        solved["shank"]["band"],
        scale_s, scale_t, clips, log)

    log.section("Halo")
    solved["head"]["halo"] = validate_halo(
        solved["head"].get("halo"),
        _side("halo"), _top("halo"),
        scale_s, scale_t, clips, log)

    log.section("Gallery")
    solved["head"]["gallery"] = validate_gallery(
        solved["head"].get("gallery"),
        _side("gallery"),
        scale_s, clips, log)

    log.section("Shoulder")
    solved["shank"]["shoulder"] = validate_shoulder(
        solved["shank"].get("shoulder"),
        _side("shoulder"),
        scale_s, clips, log)

    log.section("Side Stones")
    solved["shank"]["side_stones"] = validate_side_stones(
        solved["shank"].get("side_stones"),
        _side("side_stones"),
        scale_s, clips, log)

    n_clamped = sum(1 for v in clips.values() if v.get("clamped"))
    log.ok(f"Validation complete: {len(clips)} fields checked, "
           f"{n_clamped} clamped to annotation bounds")

    result = copy.deepcopy(solved_doc)
    result["solved_3d"] = solved
    result["validation"] = {
        "clips":       clips,
        "n_checked":   len(clips),
        "n_clamped":   n_clamped,
        "tolerances":  TOL,
    }
    result["metadata"] = {**result.get("metadata", {}), "stage": "s4b_validate"}
    return result


def run(in_path: str, coco_path: str, out_path: str,
        log: StageLogger = None) -> dict:
    log = log or StageLogger("s4b", LOG_DIR)
    log.section("Annotation-Anchored Validator")
    solved_doc = load(in_path)
    result     = validate(solved_doc, coco_path, log)
    save(result, out_path)
    log.ok(f"written → {out_path}")
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(
        description="Stage 4b — Annotation-Anchored Validator")
    ap.add_argument("--in",   dest="input",  default=f"{JSON_DIR}/s4_solved.json")
    ap.add_argument("--coco", required=True,
                    help="Path to the COCO annotation file used in Stage 1.")
    ap.add_argument("--out",  dest="output", default=f"{JSON_DIR}/s4b_validated.json")
    a = ap.parse_args()
    log = StageLogger("s4b", LOG_DIR)
    run(a.input, a.coco, a.output, log)