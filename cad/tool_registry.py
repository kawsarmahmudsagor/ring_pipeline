# cad/tool_registry.py
# ─────────────────────────────────────────────────────────────────────────────
# Tool registry: maps the logical tool names that the LLM planner emits to
# the concrete FreeCAD Part API calls that freecad_script.py executes.
#
# Each entry has:
#   description  — what the tool does (shown to the LLM in the system prompt)
#   params       — ordered list of parameter dicts { name, type, required, doc }
#   freecad_fn   — the Python function name used in freecad_script.py
#
# The planner only needs to know "description" and "params".
# freecad_script.py uses "freecad_fn" to dispatch tool calls.
# ─────────────────────────────────────────────────────────────────────────────

TOOLS = {

    # ── Band / shank ──────────────────────────────────────────────────────────

    "make_band": {
        "description": (
            "Create the ring band (shank) as a lofted annulus. "
            "The band is centred at the origin, lies in the XY plane, and the finger goes along the Z axis. "
            "Pass shape_hints (derived by the pipeline from COCO annotations) to control the cross-section profile."
        ),
        "params": [
            {"name": "inner_radius_mm",  "type": "float", "required": True,
             "doc": "Bore radius of the ring (mm)."},
            {"name": "thickness_mm",     "type": "float", "required": True,
             "doc": "Radial wall thickness of the band (mm)."},
            {"name": "top_width_mm",     "type": "float", "required": False,
             "doc": "Band width at the top (near head). Defaults to bottom_width_mm."},
            {"name": "bottom_width_mm",  "type": "float", "required": False,
             "doc": "Band width at the bottom. If equal to top_width_mm, produces a uniform band."},
            {"name": "shape_hints",      "type": "dict",  "required": False,
             "doc": (
                 "Per-ring geometry hints injected by Stage 4b. Keys: "
                 "profile ('comfort'|'flat'|'knife'), "
                 "taper_ratio (top_width/bottom_width), "
                 "num_profile_pts (24|32|48), "
                 "t_side_frac (0.15–0.45 inner-edge blend fraction). "
                 "Copy verbatim from solved_3d.shank.band._shape_hints."
             )},
            {"name": "label",            "type": "str",   "required": False,
             "doc": "FreeCAD object label. Default: 'Band'."},
        ],
        "freecad_fn": "make_band",
    },

    # ── Prongs ────────────────────────────────────────────────────────────────

    "make_prongs": {
        "description": (
            "Place prongs around the centre stone. "
            "Prong style (cathedral/tulip/claw/round), taper, and flare are "
            "controlled by shape_hints derived from COCO annotations."
        ),
        "params": [
            {"name": "positions",    "type": "list[list[float]]", "required": True,
             "doc": "[[x, y, z], ...] base-centre of each prong in mm. Y is up."},
            {"name": "radius_mm",    "type": "float", "required": True,
             "doc": "Prong base radius (mm)."},
            {"name": "height_mm",    "type": "float", "required": True,
             "doc": "Prong height from base to tip (mm)."},
            {"name": "shape_hints",  "type": "dict",  "required": False,
             "doc": (
                 "Per-ring prong hints from Stage 4b. Keys: "
                 "style ('cathedral'|'tulip'|'claw'|'round'), "
                 "taper (tip_radius/base_radius, 0.5–1.0), "
                 "flare_angle_deg (outward lean of prong axis). "
                 "Copy verbatim from solved_3d.head.prongs._shape_hints."
             )},
            {"name": "label",        "type": "str",   "required": False,
             "doc": "Base label; each prong gets a numeric suffix."},
        ],
        "freecad_fn": "make_prongs",
    },

    # ── Centre stone ──────────────────────────────────────────────────────────

    "place_center_stone": {
        "description": (
            "Place a representative centre stone solid (sphere or ellipsoid). "
            "The stone is kept as a separate solid for visual reference; "
            "it is not subtracted from the band."
        ),
        "params": [
            {"name": "position",    "type": "list[float]", "required": True,
             "doc": "[x, y, z] centre of the stone (mm). Y is up."},
            {"name": "radius_mm",   "type": "float",       "required": True,
             "doc": "Equivalent radius of the stone (mm)."},
            {"name": "height_mm",   "type": "float",       "required": False,
             "doc": "Stone height (mm). If different from 2*radius, produces an oblate/prolate shape."},
            {"name": "shape",       "type": "str",         "required": False,
             "doc": "Stone shape hint: 'round' (default), 'oval', 'cushion', 'princess'."},
            {"name": "label",       "type": "str",         "required": False,
             "doc": "FreeCAD object label. Default: 'CenterStone'."},
        ],
        "freecad_fn": "place_center_stone",
    },

    # ── Halo ──────────────────────────────────────────────────────────────────

    "make_halo": {
        "description": (
            "Build a halo frame (a flat annular ring) that surrounds the centre stone "
            "at the girdle level."
        ),
        "params": [
            {"name": "position",         "type": "list[float]", "required": True,
             "doc": "[x, y, z] centre of the halo (mm). Y is up."},
            {"name": "outer_half_x_mm",  "type": "float",       "required": True,
             "doc": "Outer half-extent in X (mm). Must exceed stone radius + margin."},
            {"name": "outer_half_z_mm",  "type": "float",       "required": True,
             "doc": "Outer half-extent in Z (mm). Must exceed stone radius + margin."},
            {"name": "inner_half_x_mm",  "type": "float",       "required": False,
             "doc": "Inner opening half-extent X (mm). Defaults to stone radius."},
            {"name": "frame_height_mm",  "type": "float",       "required": True,
             "doc": "Thickness of the halo frame in Y (mm)."},
            {"name": "label",            "type": "str",         "required": False,
             "doc": "FreeCAD object label. Default: 'Halo'."},
        ],
        "freecad_fn": "make_halo",
    },

    # ── Gallery ───────────────────────────────────────────────────────────────

    "make_gallery": {
        "description": (
            "Build the gallery: a structural connector between the band top and the "
            "prong base. Implemented as a frustum (truncated cone) or short cylinder."
        ),
        "params": [
            {"name": "position",    "type": "list[float]", "required": True,
             "doc": "[x, y, z] centroid of the gallery (mm). Y is up."},
            {"name": "height_mm",   "type": "float",       "required": True,
             "doc": "Gallery height in Y (mm)."},
            {"name": "width_mm",    "type": "float",       "required": True,
             "doc": "Gallery outer diameter at its widest point (mm)."},
            {"name": "label",       "type": "str",         "required": False,
             "doc": "FreeCAD object label. Default: 'Gallery'."},
        ],
        "freecad_fn": "make_gallery",
    },

    # ── Bridge ────────────────────────────────────────────────────────────────

    "make_bridge": {
        "description": (
            "Build the bridge: a thin cross-member connecting the two gallery sides "
            "underneath the centre stone."
        ),
        "params": [
            {"name": "position",    "type": "list[float]", "required": True,
             "doc": "[x, y, z] centre of the bridge bar (mm). Y is up."},
            {"name": "width_mm",    "type": "float",       "required": True,
             "doc": "Bridge span in X (mm)."},
            {"name": "height_mm",   "type": "float",       "required": True,
             "doc": "Bridge cross-section height in Y (mm)."},
            {"name": "depth_mm",    "type": "float",       "required": False,
             "doc": "Bridge depth in Z (mm). Defaults to height_mm."},
            {"name": "label",       "type": "str",         "required": False,
             "doc": "FreeCAD object label. Default: 'Bridge'."},
        ],
        "freecad_fn": "make_bridge",
    },

    # ── Shoulder ──────────────────────────────────────────────────────────────

    "make_shoulder": {
        "description": (
            "Build the shoulder transition: the flared section where the band widens "
            "to meet the head. Implemented as a lofted solid between band cross-section "
            "and head base cross-section."
        ),
        "params": [
            {"name": "position",    "type": "list[float]", "required": True,
             "doc": "[x, y, z] centroid of the shoulder region (mm)."},
            {"name": "height_mm",   "type": "float",       "required": True,
             "doc": "Shoulder height in Y (mm)."},
            {"name": "width_mm",    "type": "float",       "required": True,
             "doc": "Shoulder width at top (mm). Must be >= band top width."},
            {"name": "depth_mm",    "type": "float",       "required": True,
             "doc": "Shoulder depth in Z (mm)."},
            {"name": "band_outer_radius_mm", "type": "float", "required": True,
             "doc": "Outer radius of the band (used as the bottom loft profile)."},
            {"name": "label",       "type": "str",         "required": False,
             "doc": "FreeCAD object label. Default: 'Shoulder'."},
        ],
        "freecad_fn": "make_shoulder",
    },

    # ── Side stones ───────────────────────────────────────────────────────────

    "make_side_stones": {
        "description": (
            "Distribute small round stones along the shoulder surface (pavé or channel). "
            "Each stone is represented as a sphere placed on the band/shoulder surface."
        ),
        "params": [
            {"name": "stone_radius_mm",  "type": "float",       "required": True,
             "doc": "Radius of each side stone (mm)."},
            {"name": "vertical_span_mm", "type": "float",       "required": True,
             "doc": "Y-extent of the stone group (mm). Stones are distributed evenly."},
            {"name": "band_outer_radius_mm", "type": "float",   "required": True,
             "doc": "Outer radius of the band — stones sit on this surface."},
            {"name": "placement",        "type": "str",         "required": False,
             "doc": "'band_surface' (default) or 'shoulder_surface'."},
            {"name": "label",            "type": "str",         "required": False,
             "doc": "Base label. Default: 'SideStone'."},
        ],
        "freecad_fn": "make_side_stones",
    },

    # ── Union / fuse ──────────────────────────────────────────────────────────

    "fuse_all": {
        "description": (
            "Boolean-union all previously created solids into a single compound shape "
            "and export it. Call this as the final step."
        ),
        "params": [
            {"name": "output_path",  "type": "str", "required": True,
             "doc": "Absolute path for the output STL file."},
            {"name": "linear_deflection", "type": "float", "required": False,
             "doc": "Mesh quality: smaller = finer STL (default 0.1)."},
        ],
        "freecad_fn": "fuse_all",
    },
}


def tool_descriptions_for_llm() -> str:
    """Return a compact tool catalogue string for the LLM system prompt."""
    lines = []
    for name, info in TOOLS.items():
        lines.append(f"### {name}")
        lines.append(info["description"])
        lines.append("Parameters:")
        for p in info["params"]:
            req = "required" if p["required"] else "optional"
            lines.append(f"  - {p['name']} ({p['type']}, {req}): {p['doc']}")
        lines.append("")
    return "\n".join(lines)


def validate_plan(plan: list) -> list[str]:
    """
    Light validation of an LLM-generated plan.
    Returns a list of warning strings (empty = all ok).
    """
    warnings = []
    seen_tools = [step.get("tool") for step in plan]

    if "make_band" not in seen_tools:
        warnings.append("Plan is missing 'make_band' — band will not be generated.")
    if "fuse_all" not in seen_tools:
        warnings.append("Plan is missing 'fuse_all' — no STL will be exported.")
    elif seen_tools[-1] != "fuse_all":
        warnings.append("'fuse_all' is not the last step — move it to the end.")

    for i, step in enumerate(plan):
        tool = step.get("tool")
        if tool not in TOOLS:
            warnings.append(f"Step {i}: unknown tool '{tool}'.")
            continue
        params = step.get("params", {})
        for p in TOOLS[tool]["params"]:
            if p["required"] and p["name"] not in params:
                warnings.append(
                    f"Step {i} ({tool}): missing required param '{p['name']}'."
                )
    return warnings