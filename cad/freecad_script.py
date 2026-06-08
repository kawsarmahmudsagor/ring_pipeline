# cad/freecad_script.py
# ─────────────────────────────────────────────────────────────────────────────
# FreeCAD execution script content.
# freecad_runner.py calls build_script(plan, stl_path) to get the full
# Python source that runs inside FreeCADCmd.
#
# Coordinate convention (same as the rest of the pipeline):
#   Y = ring axis (up).  X/Z = radial plane.  Origin = bore centre.
#
# What changed from the original:
#   make_band   — now driven by _shape_hints: profile, taper_ratio,
#                 num_profile_pts, t_side_frac.  Three cross-section
#                 profiles: comfort (D), flat, knife-edge.
#   make_prongs — now driven by _shape_hints: style (cathedral/tulip/
#                 claw/round), taper, flare_angle_deg.  Each style
#                 produces a distinct prong geometry.
# ─────────────────────────────────────────────────────────────────────────────

import json

_HEADER = """\
import sys, json, math
import FreeCAD as App
import Part

Vec = App.Vector

def _v(x, y, z):
    return Vec(float(x), float(y), float(z))

_SHAPES = []

# ── Tool implementations ──────────────────────────────────────────────────────

def make_band(inner_radius_mm, thickness_mm,
              top_width_mm=None, bottom_width_mm=None,
              shape_hints=None, label="Band"):
    \"\"\"
    Build the ring shank as a lofted annulus.

    shape_hints (dict, optional) — injected by Stage 4b:
        profile         : "comfort" | "flat" | "knife"
        taper_ratio     : top_width / bottom_width
        num_profile_pts : number of loft cross-sections around the ring
        t_side_frac     : inner-edge blend fraction (0.15–0.45)
    \"\"\"
    inner_r = float(inner_radius_mm)
    thick   = float(thickness_mm)

    # ── Resolve widths ────────────────────────────────────────────────────────
    if top_width_mm is not None:
        w_top = float(top_width_mm)
    elif bottom_width_mm is not None:
        w_top = float(bottom_width_mm)
    else:
        w_top = thick * 3.0

    if bottom_width_mm is not None:
        w_bot = float(bottom_width_mm)
    else:
        w_bot = w_top

    # ── Shape hints with defaults ─────────────────────────────────────────────
    hints       = shape_hints or {}
    profile     = hints.get("profile", "comfort")
    num_steps   = int(hints.get("num_profile_pts", 24))
    t_side_frac = float(hints.get("t_side_frac", 0.30))

    rmid     = inner_r + thick / 2.0
    t_side   = max(0.2, min(thick * t_side_frac, thick - 0.2))

    def local_to_3d(u, v_coord, theta):
        rad = rmid + u
        return _v(rad * math.cos(theta), rad * math.sin(theta), v_coord)

    def make_section(theta, w):
        \"\"\"
        Return a closed Wire for one cross-section of the band.

        profile == "comfort"  → D-profile: flat inner face, rounded outer face
        profile == "flat"     → rectangular cross-section (chamfered corners)
        profile == "knife"    → inner flat, pinched outer ridge
        \"\"\"
        p_inner_bot = local_to_3d(-thick/2,  -w/2, theta)
        p_inner_top = local_to_3d(-thick/2,   w/2, theta)

        if profile == "flat":
            # Chamfered rectangle — four straight edges
            ch = min(0.3, thick * 0.15, w * 0.15)
            p1 = local_to_3d(-thick/2,      -w/2 + ch, theta)
            p2 = local_to_3d(-thick/2,       w/2 - ch, theta)
            p3 = local_to_3d(-thick/2 + ch,  w/2,      theta)
            p4 = local_to_3d( thick/2 - ch,  w/2,      theta)
            p5 = local_to_3d( thick/2,       w/2 - ch, theta)
            p6 = local_to_3d( thick/2,      -w/2 + ch, theta)
            p7 = local_to_3d( thick/2 - ch, -w/2,      theta)
            p8 = local_to_3d(-thick/2 + ch, -w/2,      theta)
            edges = [
                Part.makeLine(p1, p2),
                Part.makeLine(p2, p3),
                Part.makeLine(p3, p4),
                Part.makeLine(p4, p5),
                Part.makeLine(p5, p6),
                Part.makeLine(p6, p7),
                Part.makeLine(p7, p8),
                Part.makeLine(p8, p1),
            ]

        elif profile == "knife":
            # Flat inner face, sharply pinched outer ridge
            p_blend_bot = local_to_3d(-thick/2 + t_side, -w/2, theta)
            p_blend_top = local_to_3d(-thick/2 + t_side,  w/2, theta)
            p_ridge     = local_to_3d( thick/2,            0.0, theta)
            edges = [
                Part.makeLine(p_inner_bot, p_inner_top),
                Part.makeLine(p_inner_top, p_blend_top),
                Part.makeLine(p_blend_top, p_ridge),
                Part.makeLine(p_ridge,     p_blend_bot),
                Part.makeLine(p_blend_bot, p_inner_bot),
            ]

        else:  # "comfort" — D-profile with arc on outer face
            p_blend_bot = local_to_3d(-thick/2 + t_side, -w/2, theta)
            p_blend_top = local_to_3d(-thick/2 + t_side,  w/2, theta)
            p_outer_mid = local_to_3d( thick/2,            0.0, theta)
            edges = [
                Part.makeLine(p_inner_bot,  p_inner_top),
                Part.makeLine(p_inner_top,  p_blend_top),
                Part.Arc(p_blend_top, p_outer_mid, p_blend_bot).toShape(),
                Part.makeLine(p_blend_bot,  p_inner_bot),
            ]

        return Part.Wire(edges)

    # ── Loft ──────────────────────────────────────────────────────────────────
    wires = []
    for i in range(num_steps):
        theta = 2.0 * math.pi * i / num_steps
        # Taper: use sine interpolation so the top/bottom transition is smooth
        t  = (math.sin(theta) + 1.0) / 2.0
        w  = w_bot + (w_top - w_bot) * t
        wires.append(make_section(theta, w))

    try:
        band = Part.makeLoft(wires, True, False, True)
    except Exception:
        band = Part.makeLoft(wires + [wires[0]], True)

    print("[freecad] %s profile=%s taper=%.2f outer_r=%.3f inner_r=%.3f "
          "thick=%.3f w_top=%.3f w_bot=%.3f pts=%d"
          % (label, profile, w_top / max(w_bot, 1e-6),
             inner_r + thick, inner_r, thick, w_top, w_bot, num_steps))
    return band


def make_prongs(positions, radius_mm, height_mm,
                shape_hints=None, label="Prong"):
    \"\"\"
    Place prongs around the centre stone.

    shape_hints (dict, optional) — injected by Stage 4b:
        style           : "cathedral" | "tulip" | "claw" | "round"
        taper           : base-to-tip radius multiplier (0.5–1.0)
        flare_angle_deg : outward lean of prong axis from vertical (degrees)
    \"\"\"
    r      = float(radius_mm)
    h      = float(height_mm)
    hints  = shape_hints or {}
    style  = hints.get("style", "round")
    taper  = float(hints.get("taper", 0.85))      # tip_radius = r * taper
    flare  = math.radians(float(hints.get("flare_angle_deg", 3.0)))

    r_tip  = max(0.1, r * taper)

    def _prong(bx, by, bz):
        \"\"\"Build one prong solid centred at base (bx, by, bz).\"\"\"
        # Direction: flare outward from ring centre (XZ plane, Y up)
        xz_dist = math.hypot(bx, bz)
        if xz_dist < 1e-6:
            dx_n, dz_n = 1.0, 0.0
        else:
            dx_n, dz_n = bx / xz_dist, bz / xz_dist

        # Prong axis: mostly Y-up, leaning outward by flare angle
        ax = math.sin(flare) * dx_n
        ay = math.cos(flare)
        az = math.sin(flare) * dz_n
        axis_vec = _v(ax, ay, az)

        if style == "claw":
            # Tapered cylinder + elongated hook tip
            body = Part.makeCylinder(r, h * 0.75, _v(bx, by, bz), axis_vec)
            tip_centre = _v(bx + ax * h * 0.75,
                            by + ay * h * 0.75,
                            bz + az * h * 0.75)
            tip  = Part.makeSphere(r_tip, tip_centre)
            # Hook: small torus-like bend — approximate with a rotated cylinder
            hook_len = h * 0.30
            hook_ax  = _v(-dx_n * ay, abs(ax), -dz_n * ay)   # perpendicular lean
            hook     = Part.makeCylinder(r_tip * 0.8, hook_len, tip_centre, hook_ax)
            return body.fuse(tip).fuse(hook)

        elif style == "tulip":
            # Narrowing stem + flared cup at top
            stem   = Part.makeCylinder(r, h * 0.65, _v(bx, by, bz), axis_vec)
            neck_c = _v(bx + ax * h * 0.65, by + ay * h * 0.65,
                        bz + az * h * 0.65)
            neck   = Part.makeSphere(r_tip, neck_c)
            # Cup: wider sphere at very tip
            cup_c  = _v(bx + ax * h * 0.90, by + ay * h * 0.90,
                        bz + az * h * 0.90)
            cup    = Part.makeSphere(r * 0.90, cup_c)
            return stem.fuse(neck).fuse(cup)

        elif style == "cathedral":
            # Straight tapered cylinder + rounded cap, no extra flair
            body  = Part.makeCylinder(r, h, _v(bx, by, bz), axis_vec)
            tip_c = _v(bx + ax * h, by + ay * h, bz + az * h)
            tip   = Part.makeSphere(r_tip, tip_c)
            return body.fuse(tip)

        else:  # "round" — simple cylinder + spherical cap
            body  = Part.makeCylinder(r, h, _v(bx, by, bz), axis_vec)
            tip_c = _v(bx + ax * h, by + ay * h, bz + az * h)
            tip   = Part.makeSphere(r_tip, tip_c)
            return body.fuse(tip)

    shapes = []
    for i, pos in enumerate(positions):
        bx, by, bz = float(pos[0]), float(pos[1]), float(pos[2])
        s = _prong(bx, by, bz)
        shapes.append(s)
        print("[freecad] %s_%d  style=%s base=(%.2f,%.2f,%.2f) "
              "r=%.3f r_tip=%.3f h=%.3f flare=%.1f°"
              % (label, i, style, bx, by, bz, r, r_tip, h,
                 math.degrees(flare)))

    if not shapes:
        return None
    result = shapes[0]
    for s in shapes[1:]:
        result = result.fuse(s)
    return result


def place_center_stone(position, radius_mm, height_mm=None,
                       shape="round", label="CenterStone"):
    r  = float(radius_mm)
    cx, cy, cz = float(position[0]), float(position[1]), float(position[2])
    h  = float(height_mm) if height_mm else r * 2
    sph = Part.makeSphere(r, _v(0, 0, 0))
    if abs(h - r * 2) > 0.01:
        mat = App.Matrix()
        mat.scale(1.0, h / (r * 2), 1.0)
        sph = sph.transformGeometry(mat)
    sph.translate(_v(cx, cy, cz))
    print("[freecad] %s: centre=(%.2f,%.2f,%.2f) r=%s h=%s" % (label, cx, cy, cz, r, h))
    return sph


def make_halo(position, outer_half_x_mm, outer_half_z_mm,
              inner_half_x_mm=None, frame_height_mm=1.2, label="Halo"):
    ox = float(outer_half_x_mm)
    oz = float(outer_half_z_mm)
    ix = float(inner_half_x_mm) if inner_half_x_mm else ox * 0.7
    iz = ix * (oz / ox)
    fh = float(frame_height_mm)
    cx, cy, cz = [float(v) for v in position]

    outer = Part.makeCylinder(ox, fh, _v(0, -fh/2, 0), _v(0, 1, 0))
    inner = Part.makeCylinder(ix, fh * 1.1, _v(0, -fh/2 * 1.1, 0), _v(0, 1, 0))

    if abs(ox - oz) > 0.01:
        mat_out = App.Matrix()
        mat_out.scale(1.0, 1.0, oz / ox)
        outer = outer.transformGeometry(mat_out)
        mat_in = App.Matrix()
        mat_in.scale(1.0, 1.0, iz / ix)
        inner = inner.transformGeometry(mat_in)

    halo = outer.cut(inner)
    halo.translate(_v(cx, cy, cz))
    print("[freecad] %s: ox=%s oz=%s fh=%s" % (label, ox, oz, fh))
    return halo


def make_gallery(position, height_mm, width_mm, label="Gallery"):
    r_outer = float(width_mm) / 2.0
    r_inner = r_outer - 1.2
    if r_inner < 0.5:
        r_inner = r_outer * 0.7
    h = float(height_mm)
    cx, cy, cz = [float(v) for v in position]

    outer = Part.makeCylinder(r_outer, h, _v(cx, cy - h / 2, cz), _v(0, 1, 0))
    inner = Part.makeCylinder(r_inner, h * 1.1, _v(cx, cy - h / 2 * 1.1, cz), _v(0, 1, 0))
    gallery = outer.cut(inner)
    print("[freecad] %s (hollow bezel): r=%.3f h=%.3f" % (label, r_outer, h))
    return gallery


def make_bridge(position, width_mm, height_mm, depth_mm=None, label="Bridge"):
    w = float(width_mm)
    h = float(height_mm)
    d = float(depth_mm) if depth_mm else h
    cx, cy, cz = [float(v) for v in position]
    box = Part.makeBox(w, h, d, _v(cx - w / 2, cy - h / 2, cz - d / 2))
    print("[freecad] %s: w=%s h=%s d=%s" % (label, w, h, d))
    return box


def make_shoulder(position, height_mm, width_mm, depth_mm,
                  band_outer_radius_mm, label="Shoulder"):
    h     = float(height_mm)
    w     = float(width_mm)
    d     = float(depth_mm)
    r_out = float(band_outer_radius_mm)
    cx, cy, cz = [float(v) for v in position]

    Y_bot  = r_out
    Y_top  = Y_bot + h
    t_arm  = max(1.2, min(1.8, w * 0.25))

    # Flare angle derived from width-to-height ratio so wider shoulders
    # sweep out more generously.
    flare_base  = min(42.0, max(20.0, 15.0 + (w / max(h, 0.1)) * 8.0))
    flare_mid   = flare_base * 0.48

    def make_profile_wire(theta, r_start, r_thick, depth):
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)
        p1 = _v(r_start * cos_t,           r_start * sin_t,           -depth/2)
        p2 = _v(r_start * cos_t,           r_start * sin_t,            depth/2)
        p3 = _v((r_start + r_thick)*cos_t, (r_start + r_thick)*sin_t,  depth/2)
        p4 = _v((r_start + r_thick)*cos_t, (r_start + r_thick)*sin_t, -depth/2)
        return Part.Wire([
            Part.makeLine(p1, p2),
            Part.makeLine(p2, p3),
            Part.makeLine(p3, p4),
            Part.makeLine(p4, p1),
        ])

    wires_l = [
        make_profile_wire(math.radians(90 + flare_base), r_out - 0.4, t_arm, d),
        make_profile_wire(math.radians(90 + flare_mid),  r_out - 0.2, t_arm, d),
        Part.Wire([
            Part.makeLine(_v(-w/2,        Y_top, -d/2), _v(-w/2,        Y_top,  d/2)),
            Part.makeLine(_v(-w/2,        Y_top,  d/2), _v(-w/2+t_arm,  Y_top,  d/2)),
            Part.makeLine(_v(-w/2+t_arm,  Y_top,  d/2), _v(-w/2+t_arm,  Y_top, -d/2)),
            Part.makeLine(_v(-w/2+t_arm,  Y_top, -d/2), _v(-w/2,        Y_top, -d/2)),
        ]),
    ]

    wires_r = [
        make_profile_wire(math.radians(90 - flare_base), r_out - 0.4, t_arm, d),
        make_profile_wire(math.radians(90 - flare_mid),  r_out - 0.2, t_arm, d),
        Part.Wire([
            Part.makeLine(_v(w/2-t_arm,  Y_top, -d/2), _v(w/2-t_arm,  Y_top,  d/2)),
            Part.makeLine(_v(w/2-t_arm,  Y_top,  d/2), _v(w/2,        Y_top,  d/2)),
            Part.makeLine(_v(w/2,        Y_top,  d/2), _v(w/2,        Y_top, -d/2)),
            Part.makeLine(_v(w/2,        Y_top, -d/2), _v(w/2-t_arm,  Y_top, -d/2)),
        ]),
    ]

    arm_l = Part.makeLoft(wires_l, True)
    arm_r = Part.makeLoft(wires_r, True)
    shoulder = arm_l.fuse(arm_r)
    print("[freecad] %s: h=%.2f w=%.2f d=%.2f flare=%.1f°"
          % (label, h, w, d, flare_base))
    return shoulder


def make_side_stones(stone_radius_mm, vertical_span_mm,
                     band_outer_radius_mm, placement="band_surface",
                     label="SideStone"):
    r    = float(stone_radius_mm)
    span = float(vertical_span_mm)
    br   = float(band_outer_radius_mm)

    R           = br + r * 0.3
    delta_theta = span / R
    start_theta = math.radians(12.0)
    end_theta   = start_theta + delta_theta

    diameter = r * 2.2
    n_stones = max(1, int(span / diameter))

    shapes = []
    for i in range(n_stones):
        t            = (i + 0.5) / n_stones
        theta_offset = start_theta + (end_theta - start_theta) * t

        t_left = math.radians(90) + theta_offset
        sph_l  = Part.makeSphere(r, _v(R*math.cos(t_left), R*math.sin(t_left), 0.0))
        shapes.append(sph_l)

        t_right = math.radians(90) - theta_offset
        sph_r   = Part.makeSphere(r, _v(R*math.cos(t_right), R*math.sin(t_right), 0.0))
        shapes.append(sph_r)

    if not shapes:
        return None
    result = shapes[0]
    for s in shapes[1:]:
        result = result.fuse(s)
    print("[freecad] %s: n=%d×2 r=%.2f span=%.2f" % (label, n_stones, r, span))
    return result


def fuse_all(output_path, linear_deflection=0.1):
    if not _SHAPES:
        print("[freecad] ERROR: no shapes to export!")
        sys.exit(1)
    print("[freecad] fusing %d shape(s) ..." % len(_SHAPES))
    result = _SHAPES[0]
    for s in _SHAPES[1:]:
        try:
            result = result.fuse(s)
        except Exception as e:
            print("[freecad] WARN fuse error (%s), using compound fallback" % e)
            result = Part.makeCompound([result, s])
    result.exportStl(output_path, float(linear_deflection))
    print("[freecad] STL written -> %s" % output_path)


DISPATCH = {
    "make_band":          make_band,
    "make_prongs":        make_prongs,
    "place_center_stone": place_center_stone,
    "make_halo":          make_halo,
    "make_gallery":       make_gallery,
    "make_bridge":        make_bridge,
    "make_shoulder":      make_shoulder,
    "make_side_stones":   make_side_stones,
    "fuse_all":           fuse_all,
}
"""

_FOOTER = """\
print("[freecad] Executing %d-step plan" % len(PLAN))

for step_idx, step in enumerate(PLAN):
    tool    = step.get("tool", "")
    params  = step.get("params", {})
    comment = step.get("comment", "")
    print("\\n[freecad] Step %d/%d: %s  # %s" % (step_idx + 1, len(PLAN), tool, comment))

    fn = DISPATCH.get(tool)
    if fn is None:
        print("[freecad] WARN: unknown tool '%s' -- skipping" % tool)
        continue

    if tool == "fuse_all":
        if "output_path" not in params:
            params["output_path"] = STL_PATH
        fn(**params)
        break

    try:
        shape = fn(**params)
    except Exception as exc:
        import traceback
        print("[freecad] ERROR in %s: %s" % (tool, exc))
        traceback.print_exc()
        sys.exit(1)

    if shape is not None:
        _SHAPES.append(shape)

print("[freecad] done.")
"""


def build_script(plan: list, stl_path: str) -> str:
    """
    Build the complete FreeCAD Python script source.
    The plan and stl_path are embedded as literal JSON/string assignments
    so no .format() substitution is needed in the function bodies.
    """
    plan_assignment = "PLAN = %s\n" % json.dumps(plan, indent=2)
    stl_assignment  = "STL_PATH = %s\n" % json.dumps(stl_path)
    return "\n".join([
        _HEADER,
        plan_assignment,
        stl_assignment,
        _FOOTER,
    ])