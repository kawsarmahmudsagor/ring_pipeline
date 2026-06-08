# utils/schema.py
"""
Schema builder, validator, and JSON I/O helpers.

The canonical ring schema:
{
  "head":  { "center_stone", "prongs", "halo", "gallery", "bridge" },
  "shank": { "band", "shoulder", "side_stones" },
  "metadata": { ... }
}
"""

import json
from pathlib import Path


# ── Empty schema factory ──────────────────────────────────────────────────────

def empty_schema() -> dict:
    return {
        "head": {
            "center_stone": None,
            "prongs":       None,
            "halo":         None,
            "gallery":      None,
            "bridge":       None,
        },
        "shank": {
            "band":        None,
            "shoulder":    None,
            "side_stones": None,
        },
        "metadata": {},
    }


# ── Presence summary ──────────────────────────────────────────────────────────

def presence(schema: dict) -> dict:
    """Return a bool map of which components are populated."""
    return {
        "head":  {k: v is not None for k, v in schema["head"].items()},
        "shank": {k: v is not None for k, v in schema["shank"].items()},
    }


# ── Topology detection ────────────────────────────────────────────────────────

def detect_topology(schema: dict) -> str:
    """
    Determine ring style from component presence.

    Rules (checked in order, first match wins):
      halo                          → halo_ring
      gallery + shoulder            → cathedral
      side_stones                   → pave_shoulder
      shoulder (no gallery)         → tapered_solitaire
      default                       → solitaire
    """
    h = schema["head"]
    s = schema["shank"]

    has = lambda section, key: section.get(key) is not None

    if has(h, "halo"):
        return "halo_ring"
    if has(h, "gallery") and has(s, "shoulder"):
        return "cathedral"
    if has(s, "side_stones"):
        return "pave_shoulder"
    if has(s, "shoulder"):
        return "tapered_solitaire"
    return "solitaire"


# ── Validation ────────────────────────────────────────────────────────────────

REQUIRED_ALWAYS = [
    ("head",  "center_stone"),
    ("head",  "prongs"),
    ("shank", "band"),
]

def validate(schema: dict) -> list[str]:
    """
    Return a list of validation error strings.
    Empty list = valid.
    """
    errors = []
    for section, key in REQUIRED_ALWAYS:
        if schema[section].get(key) is None:
            errors.append(f"MISSING REQUIRED: {section}.{key}")

    # Band sanity
    band = schema["shank"].get("band")
    if band:
        if band.get("inner_radius_mm", 0) <= 0:
            errors.append("band.inner_radius_mm must be > 0")
        if band.get("thickness_mm", 0) <= 0:
            errors.append("band.thickness_mm must be > 0")

    # Stone sanity
    stone = schema["head"].get("center_stone")
    if stone:
        if stone.get("radius_mm", 0) <= 0:
            errors.append("center_stone.radius_mm must be > 0")

    return errors


# ── JSON I/O ──────────────────────────────────────────────────────────────────

def load(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def save(data: dict, path: str):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)