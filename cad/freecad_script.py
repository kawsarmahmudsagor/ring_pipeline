# cad/freecad_script.py
# ─────────────────────────────────────────────────────────────────────────────
# FreeCAD execution script content.
# freecad_runner.py calls build_script(plan, stl_path) to get the full
# Python source that runs inside FreeCADCmd.
#
# Only stable FreeCAD Part module APIs are used:
#   Part.makeCylinder, Part.makeSphere, Part.makeBox,
#   Part.makeTorus, Part.makeLoft, Part.Wire, Part.Face, Shape.fuse, exportStl
#
# Coordinate convention (same as the rest of the pipeline):
#   Y = ring axis (up).  X/Z = radial plane.  Origin = bore centre.
# ─────────────────────────────────────────────────────────────────────────────

import json

# ── Fixed header: FreeCAD imports and helper functions ────────────────────────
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
              top_width_mm=None, bottom_width_mm=None, label="Band"):
    inner_r = float(inner_radius_mm)
    thick = float(thickness_mm)
    w_top = float(top_width_mm) if top_width_mm is not None else (float(bottom_width_mm) if bottom_width_mm is not None else thick * 3.0)
    w_bot = float(bottom_width_mm) if bottom_width_mm is not None else w_top
    
    rmid = inner_r + thick / 2.0
    
    def local_to_3d(u, v, theta):
        rad = rmid + u
        return _v(rad * math.cos(theta), rad * math.sin(theta), v)
        
    wires = []
    num_steps = 24
    for i in range(num_steps):
        theta = 2.0 * math.pi * i / num_steps
        t = (math.sin(theta) + 1.0) / 2.0
        w = w_bot + (w_top - w_bot) * t
        
        t_side = max(0.2, min(thick * 0.3, thick - 0.2))
        
        p1 = local_to_3d(-thick/2, -w/2, theta)
        p2 = local_to_3d(-thick/2,  w/2, theta)
        p3 = local_to_3d(-thick/2 + t_side, w/2, theta)
        p4 = local_to_3d( thick/2, 0.0, theta)
        p5 = local_to_3d(-thick/2 + t_side, -w/2, theta)
        
        l1 = Part.makeLine(p1, p2)
        l2 = Part.makeLine(p2, p3)
        arc = Part.Arc(p3, p4, p5).toShape()
        l3 = Part.makeLine(p5, p1)
        
        wire = Part.Wire([l1, l2, arc, l3])
        wires.append(wire)
        
    try:
        band = Part.makeLoft(wires, True, False, True)
    except Exception:
        wires_fallback = wires + [wires[0]]
        band = Part.makeLoft(wires_fallback, True)
        
    print("[freecad] %s (tapered D-profile along Z): outer_r=%.3f inner_r=%.3f thick=%.3f w_top=%.3f w_bot=%.3f" % (label, inner_r + thick, inner_r, thick, w_top, w_bot))
    return band

def make_prongs(positions, radius_mm, height_mm, label="Prong"):
    r = float(radius_mm)
    h = float(height_mm)
    shapes = []
    for i, pos in enumerate(positions):
        x, y, z = float(pos[0]), float(pos[1]), float(pos[2])
        cyl = Part.makeCylinder(r, h, _v(x, y, z), _v(0, 1, 0))
        tip = Part.makeSphere(r, _v(x, y + h, z))
        shapes.append(cyl.fuse(tip))
        print("[freecad] %s_%d: base=(%.2f,%.2f,%.2f) r=%s h=%s" % (label, i, x, y, z, r, h))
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
    h = float(height_mm)
    w = float(width_mm)
    d = float(depth_mm)
    r_out = float(band_outer_radius_mm)
    cx, cy, cz = [float(v) for v in position]
    
    Y_bot = r_out
    Y_top = Y_bot + h
    t_arm = max(1.2, min(1.8, w * 0.25))
    
    def make_profile_wire(theta, r_start, r_thick, depth):
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)
        p1 = _v(r_start * cos_t, r_start * sin_t, -depth/2)
        p2 = _v(r_start * cos_t, r_start * sin_t,  depth/2)
        p3 = _v((r_start + r_thick) * cos_t, (r_start + r_thick) * sin_t,  depth/2)
        p4 = _v((r_start + r_thick) * cos_t, (r_start + r_thick) * sin_t, -depth/2)
        return Part.Wire([
            Part.makeLine(p1, p2),
            Part.makeLine(p2, p3),
            Part.makeLine(p3, p4),
            Part.makeLine(p4, p1)
        ])
    
    wires_l = [
        make_profile_wire(math.radians(90 + 42), r_out - 0.4, t_arm, d),
        make_profile_wire(math.radians(90 + 20), r_out - 0.2, t_arm, d),
        Part.Wire([
            Part.makeLine(_v(-w/2, Y_top, -d/2), _v(-w/2, Y_top, d/2)),
            Part.makeLine(_v(-w/2, Y_top, d/2), _v(-w/2 + t_arm, Y_top, d/2)),
            Part.makeLine(_v(-w/2 + t_arm, Y_top, d/2), _v(-w/2 + t_arm, Y_top, -d/2)),
            Part.makeLine(_v(-w/2 + t_arm, Y_top, -d/2), _v(-w/2, Y_top, -d/2))
        ])
    ]
    
    wires_r = [
        make_profile_wire(math.radians(90 - 42), r_out - 0.4, t_arm, d),
        make_profile_wire(math.radians(90 - 20), r_out - 0.2, t_arm, d),
        Part.Wire([
            Part.makeLine(_v(w/2 - t_arm, Y_top, -d/2), _v(w/2 - t_arm, Y_top, d/2)),
            Part.makeLine(_v(w/2 - t_arm, Y_top, d/2), _v(w/2, Y_top, d/2)),
            Part.makeLine(_v(w/2, Y_top, d/2), _v(w/2, Y_top, -d/2)),
            Part.makeLine(_v(w/2, Y_top, -d/2), _v(w/2 - t_arm, Y_top, -d/2))
        ])
    ]
    
    arm_l = Part.makeLoft(wires_l, True)
    arm_r = Part.makeLoft(wires_r, True)
    shoulder = arm_l.fuse(arm_r)
    print("[freecad] %s (two-arm cathedral): h=%.2f w=%.2f d=%.2f" % (label, h, w, d))
    return shoulder

def make_side_stones(stone_radius_mm, vertical_span_mm,
                     band_outer_radius_mm, placement="band_surface",
                     label="SideStone"):
    r = float(stone_radius_mm)
    span = float(vertical_span_mm)
    br = float(band_outer_radius_mm)
    
    R = br + r * 0.3
    delta_theta = span / R
    start_theta = math.radians(12.0)
    end_theta = start_theta + delta_theta
    
    diameter = r * 2.2
    n_stones = max(1, int(span / diameter))
    
    shapes = []
    for i in range(n_stones):
        t = (i + 0.5) / n_stones
        theta_offset = start_theta + (end_theta - start_theta) * t
        
        t_left = math.radians(90) + theta_offset
        lx = R * math.cos(t_left)
        ly = R * math.sin(t_left)
        lz = 0.0
        sph_l = Part.makeSphere(r, _v(lx, ly, lz))
        shapes.append(sph_l)
        print("[freecad] %s_L_%d: pos=(%.2f,%.2f,%.2f) r=%.2f" % (label, i, lx, ly, lz, r))
        
        t_right = math.radians(90) - theta_offset
        rx = R * math.cos(t_right)
        ry = R * math.sin(t_right)
        rz = 0.0
        sph_r = Part.makeSphere(r, _v(rx, ry, rz))
        shapes.append(sph_r)
        print("[freecad] %s_R_%d: pos=(%.2f,%.2f,%.2f) r=%.2f" % (label, i, rx, ry, rz, r))
        
    if not shapes:
        return None
    result = shapes[0]
    for s in shapes[1:]:
        result = result.fuse(s)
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
