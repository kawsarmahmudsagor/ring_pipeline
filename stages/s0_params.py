#!/usr/bin/env python3
# stages/s0_params.py
# ─────────────────────────────────────────────────────────────────────────────
# Stage 0 — Ring Params Loader & Normaliser
#
# Reads a ring_params JSON file (one dict, human- or ML-produced) and emits
# a normalised, validated "ring_params" block that every downstream stage can
# read from the pipeline document.
#
# The normalised block adds three extra sub-dicts that later stages consume
# directly without having to re-interpret free-text strings:
#
#   ring_params._band_hints      → profile, width_class, shank_style
#   ring_params._prong_hints     → count, style, arrangement
#   ring_params._presence_flags  → halo, side_stones, bridge, engraving
#
# Allowed values (case-insensitive, partial match accepted):
#   profile_type        half round → comfort
#                       flat / flat court → flat
#                       knife edge / knife → knife
#                       d-shape → comfort
#                       court → comfort   (British "court" = comfort)
#
#   setting_type        prong / claw → prong
#                       bezel → bezel
#                       tension → tension
#                       channel / pave / pavé → pavé
#
#   shoulder_style      cathedral → cathedral
#                       tapered / straight / split → straight
#                       bypass → bypass
#
#   gallery_type        basket → basket
#                       bezel / tube → bezel
#                       cathedral / open → open
#
#   center_stone_shape  round / brilliant → round
#                       oval → oval
#                       cushion → cushion
#                       princess / square → princess
#                       pear / teardrop → pear
#                       marquise / navette → marquise
#                       emerald / rectangle → emerald
#                       heart → heart
#
# Standalone:
#   python stages/s0_params.py --params ring_params.json \
#                              --out    output/json/s0_params.json
# ─────────────────────────────────────────────────────────────────────────────

import sys, json, argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from utils.logger import StageLogger
from utils.schema import save
from config import JSON_DIR, LOG_DIR


# ── Normalisation maps ────────────────────────────────────────────────────────

_PROFILE_MAP = {
    "half round":   "comfort",
    "half-round":   "comfort",
    "halfround":    "comfort",
    "comfort":      "comfort",
    "comfort fit":  "comfort",
    "d-shape":      "comfort",
    "d shape":      "comfort",
    "court":        "comfort",
    "flat court":   "flat",
    "flat":         "flat",
    "knife edge":   "knife",
    "knife-edge":   "knife",
    "knife":        "knife",
    "euro":         "flat",
    "european":     "flat",
}

_SETTING_MAP = {
    "prong":        "prong",
    "claw":         "prong",
    "tiffany":      "prong",
    "bezel":        "bezel",
    "full bezel":   "bezel",
    "half bezel":   "bezel",
    "tension":      "tension",
    "channel":      "channel",
    "pave":         "pave",
    "pavé":         "pave",
    "micro pave":   "pave",
    "invisible":    "invisible",
    "bar":          "bar",
    "flush":        "flush",
    "gypsy":        "flush",
}

_SHOULDER_MAP = {
    "cathedral":    "cathedral",
    "tapered":      "straight",
    "straight":     "straight",
    "plain":        "straight",
    "split":        "split",
    "bypass":       "bypass",
    "twisted":      "twisted",
    "pavé":         "pave_shoulder",
    "pave":         "pave_shoulder",
    "none":         "straight",
}

_GALLERY_MAP = {
    "basket":       "basket",
    "tiffany":      "basket",
    "open basket":  "basket",
    "bezel":        "bezel",
    "tube":         "bezel",
    "cathedral":    "open",
    "open":         "open",
    "none":         "open",
}

_STONE_SHAPE_MAP = {
    "round":        "round",
    "round brilliant": "round",
    "brilliant":    "round",
    "oval":         "oval",
    "cushion":      "cushion",
    "princess":     "princess",
    "square":       "princess",
    "pear":         "pear",
    "teardrop":     "pear",
    "marquise":     "marquise",
    "navette":      "marquise",
    "emerald":      "emerald",
    "rectangle":    "emerald",
    "asscher":      "emerald",
    "radiant":      "cushion",
    "heart":        "heart",
    "trillion":     "trillion",
    "trilliant":    "trillion",
}

_WIDTH_CLASS_MAP = {
    "narrow":   "narrow",
    "thin":     "narrow",
    "medium":   "medium",
    "standard": "medium",
    "wide":     "wide",
    "thick":    "wide",
}

_COMPLEXITY_MAP = {
    "low":      "low",
    "simple":   "low",
    "medium":   "medium",
    "moderate": "medium",
    "high":     "high",
    "complex":  "high",
}


def _norm(value: str, mapping: dict, default: str, field: str,
          log: StageLogger) -> str:
    """Case-insensitive partial-match lookup in a normalisation map."""
    if value is None:
        return default
    key = str(value).lower().strip()
    # Exact match first
    if key in mapping:
        return mapping[key]
    # Partial match (key is substring of entry)
    for k, v in mapping.items():
        if key in k or k in key:
            return v
    log.warn(f"{field}: unknown value '{value}' — using default '{default}'")
    return default


def _bool_flag(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    if isinstance(value, str):
        return value.lower() in ("true", "yes", "1")
    return default


# ── Prong arrangement geometry ────────────────────────────────────────────────
# Maps prong count → canonical XZ corner layout (normalised to unit spread).
# The actual spread_mm is filled in by S4b from annotation data.
# Each entry is a list of (x_frac, z_frac) pairs.

_PRONG_LAYOUTS = {
    2: [(0.0,  1.0), (0.0, -1.0)],
    3: [(0.0,  1.0), ( 0.866, -0.5), (-0.866, -0.5)],
    4: [(-0.707, -0.707), ( 0.707, -0.707),
        (-0.707,  0.707), ( 0.707,  0.707)],
    6: [(0.0,  1.0), ( 0.866, 0.5), ( 0.866, -0.5),
        (0.0, -1.0), (-0.866,-0.5), (-0.866,  0.5)],
    8: [(-0.924, -0.383), (-0.383, -0.924), ( 0.383, -0.924), ( 0.924, -0.383),
        ( 0.924,  0.383), ( 0.383,  0.924), (-0.383,  0.924), (-0.924,  0.383)],
}


def _prong_layout(count: int) -> list:
    """Return normalised (x,z) fraction list for given prong count."""
    if count in _PRONG_LAYOUTS:
        return _PRONG_LAYOUTS[count]
    # Evenly spaced around circle for other counts
    import math
    return [(math.sin(2 * math.pi * i / count),
             math.cos(2 * math.pi * i / count))
            for i in range(count)]


# ── Per-field geometry implications ──────────────────────────────────────────

def _band_hints_from_params(params: dict, log: StageLogger) -> dict:
    profile      = _norm(params.get("profile_type"), _PROFILE_MAP, "comfort", "profile_type", log)
    width_class  = _norm(params.get("shank_width_class"), _WIDTH_CLASS_MAP, "medium", "shank_width_class", log)
    shank_style  = _norm(params.get("shank_style"), {"plain": "plain", "split": "split",
                          "twisted": "twisted", "braided": "braided"}, "plain", "shank_style", log)

    # Width-class → approximate t_side_frac override
    t_side_frac_override = {"narrow": 0.20, "medium": 0.28, "wide": 0.38}.get(width_class, None)

    # Complexity → num_profile_pts bias
    complexity      = _norm(params.get("design_complexity"), _COMPLEXITY_MAP, "medium", "design_complexity", log)
    complexity_pts  = {"low": 0, "medium": 8, "high": 16}.get(complexity, 0)  # added to base 24

    return {
        "profile":              profile,
        "width_class":          width_class,
        "shank_style":          shank_style,
        "t_side_frac_override": t_side_frac_override,
        "complexity_pts_extra": complexity_pts,
        "source":               "ring_params",
    }


def _prong_hints_from_params(params: dict, log: StageLogger) -> dict:
    setting   = _norm(params.get("setting_type"), _SETTING_MAP, "prong", "setting_type", log)
    shoulder  = _norm(params.get("shoulder_style"), _SHOULDER_MAP, "straight", "shoulder_style", log)
    count     = int(params.get("prong_count") or 4)

    # Prong style: combine setting_type + shoulder_style signals
    if setting == "prong":
        if shoulder == "cathedral":
            style = "cathedral"
        elif count >= 6:
            style = "round"       # 6-prong round solitaire has rounded tips
        else:
            style = "claw"
    elif setting == "bezel":
        style = "bezel"           # no prongs — signal to skip make_prongs
    elif setting == "tension":
        style = "tension"
    else:
        style = "round"

    # Taper per style
    taper_map = {
        "cathedral": 0.70,
        "round":     0.80,
        "claw":      0.55,
        "tulip":     0.65,
        "bezel":     1.00,
        "tension":   1.00,
    }

    # Flare per style
    flare_map = {
        "cathedral": 5.0,
        "round":     3.0,
        "claw":      12.0,
        "tulip":     8.0,
        "bezel":     0.0,
        "tension":   0.0,
    }

    layout = _prong_layout(count)

    return {
        "count":            count,
        "style":            style,
        "taper":            taper_map.get(style, 0.75),
        "flare_angle_deg":  flare_map.get(style, 5.0),
        "layout_fractions": layout,   # normalised XZ fractions; scaled by spread_mm in S4b
        "source":           "ring_params",
    }


def _stone_hints_from_params(params: dict, log: StageLogger) -> dict:
    shape  = _norm(params.get("center_stone_shape"), _STONE_SHAPE_MAP, "round", "center_stone_shape", log)
    color  = str(params.get("center_stone_color", "colorless")).lower()
    size_c = str(params.get("center_stone_size_class", "medium")).lower()

    # Size class → approximate radius scale factor relative to ring inner_r
    size_scale = {"small": 0.28, "medium": 0.36, "large": 0.46}.get(size_c, 0.36)

    # Shape → aspect ratio (height / diameter) for ellipsoid
    # round=1.0, oval=0.7, marquise tall but narrow, etc.
    aspect_h = {
        "round":    1.0,
        "oval":     0.70,
        "cushion":  0.85,
        "princess": 0.90,
        "pear":     0.80,
        "marquise": 0.75,
        "emerald":  0.80,
        "heart":    0.80,
        "trillion": 0.60,
    }.get(shape, 1.0)

    # Shape → XZ stretch factor (x_scale relative to radius)
    # e.g. marquise is elongated in Z
    stretch_z = {
        "round":    1.0,
        "oval":     1.40,
        "cushion":  1.05,
        "princess": 1.0,
        "pear":     1.20,
        "marquise": 1.80,
        "emerald":  1.35,
        "heart":    1.0,
        "trillion": 1.0,
    }.get(shape, 1.0)

    return {
        "shape":       shape,
        "aspect_h":    aspect_h,
        "stretch_z":   stretch_z,
        "size_class":  size_c,
        "size_scale":  size_scale,
        "color":       color,
        "source":      "ring_params",
    }


def _gallery_hints_from_params(params: dict, log: StageLogger) -> dict:
    gallery_type = _norm(params.get("gallery_type"), _GALLERY_MAP, "basket",
                         "gallery_type", log)
    bridge       = _bool_flag(params.get("bridge_present"), False)
    return {
        "gallery_type":   gallery_type,   # "basket" | "bezel" | "open"
        "bridge_present": 1 if bridge else 0,
        "source":         "ring_params",
    }


def _shoulder_hints_from_params(params: dict, log: StageLogger) -> dict:
    style      = _norm(params.get("shoulder_style"), _SHOULDER_MAP, "straight", "shoulder_style", log)
    detail     = str(params.get("shoulder_detail", "none")).lower()
    # Cathedral → higher flare angles in make_shoulder
    flare_bias = {"cathedral": 1.4, "split": 1.0, "straight": 0.8,
                  "bypass": 1.2, "twisted": 1.0, "pave_shoulder": 1.1}.get(style, 1.0)
    return {
        "style":      style,
        "detail":     detail,
        "flare_bias": flare_bias,   # multiplier applied to derived shoulder flare angle
        "source":     "ring_params",
    }


def _presence_flags(params: dict, log: StageLogger) -> dict:
    halo_present        = _bool_flag(params.get("halo_present"), False)
    side_stones_present = _bool_flag(params.get("side_stones_present"), False)
    bridge_present      = _bool_flag(params.get("bridge_present"), False)
    engraving_present   = _bool_flag(params.get("engraving_present"), False)
    return {
        "halo":        1 if halo_present        else 0,
        "side_stones": 1 if side_stones_present else 0,
        "bridge":      1 if bridge_present      else 0,
        "engraving":   1 if engraving_present   else 0,
    }


# ── Main normaliser ───────────────────────────────────────────────────────────

def normalise(raw_params: dict, log: StageLogger) -> dict:
    """
    Takes a raw ring_params dict and returns a fully-normalised version with
    computed hint sub-blocks.
    """
    log.info(f"ring_type={raw_params.get('ring_type', '?')}  "
             f"setting={raw_params.get('setting_type', '?')}  "
             f"prongs={raw_params.get('prong_count', '?')}")

    result = dict(raw_params)   # shallow copy preserves all original keys

    result["_band_hints"]       = _band_hints_from_params(raw_params, log)
    result["_prong_hints"]      = _prong_hints_from_params(raw_params, log)
    result["_stone_hints"]      = _stone_hints_from_params(raw_params, log)
    result["_gallery_hints"]    = _gallery_hints_from_params(raw_params, log)
    result["_shoulder_hints"]   = _shoulder_hints_from_params(raw_params, log)
    result["_presence_flags"]   = _presence_flags(raw_params, log)

    log.ok(f"band profile={result['_band_hints']['profile']}  "
           f"prong style={result['_prong_hints']['style']}  "
           f"stone shape={result['_stone_hints']['shape']}")
    return result


def run(params_path: str, out_path: str, log: StageLogger = None) -> dict:
    log = log or StageLogger("s0", LOG_DIR)
    log.section("Ring Params Loader")

    raw = json.load(open(params_path, encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"ring_params must be a JSON object, got {type(raw)}")

    normed = normalise(raw, log)
    result = {
        "ring_params": normed,
        "metadata": {
            "params_path": str(params_path),
            "stage":       "s0_params",
        },
    }
    save(result, out_path)
    log.ok(f"written → {out_path}")
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Stage 0 — Ring Params Loader")
    ap.add_argument("--params", required=True,
                    help="Path to the ring_params JSON file.")
    ap.add_argument("--out",  dest="output",
                    default=f"{JSON_DIR}/s0_params.json")
    a = ap.parse_args()
    log = StageLogger("s0", LOG_DIR)
    run(a.params, a.output, log)