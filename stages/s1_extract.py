#!/usr/bin/env python3
# stages/s1_extract.py
# ─────────────────────────────────────────────────────────────────────────────
# Stage 1 — Component Extraction
#
# Reads a multi-view COCO annotation file (side view + top view) and emits
# the hierarchical 3-D schema:
#
#   { "head": { center_stone, prongs, halo, gallery, bridge },
#     "shank": { band, shoulder, side_stones },
#     "metadata": { ... } }
#
# Every component carries a "source" block: { side_view, top_view, confidence }
#
# Can be run standalone:
#   python stages/s1_extract.py --coco ann.json --out output/json/s1_components.json
# ─────────────────────────────────────────────────────────────────────────────

import sys, json, math, argparse
from pathlib import Path
from collections import Counter

# allow imports from project root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
from utils.geometry import (
    poly_pts, poly_centroid, poly_bbox, hull_bbox, poly_area,
    fit_circle_robust, r4, confidence
)
from utils.schema import empty_schema, save
from utils.logger import StageLogger
from config import (
    INNER_R_MM, STONE_R_MM, PRONG_R_MM,
    BAND_MIN_THICKNESS_MM, JSON_DIR, LOG_DIR
)


# ╔══════════════════════════════════════════════════════════════════════════╗
# ║  COCO INDEXING                                                           ║
# ╚══════════════════════════════════════════════════════════════════════════╝

def index_coco(coco):
    cats = {c["id"]: c["name"] for c in coco["categories"]}
    ann_by_img = {}
    for a in coco["annotations"]:
        ann_by_img.setdefault(a["image_id"], []).append(a)
    return cats, ann_by_img


def list_images(coco):
    cats, ann_by_img = index_coco(coco)
    img_meta = {im["id"]: im for im in coco.get("images", [])}
    ids = sorted(set(list(ann_by_img.keys()) + list(img_meta.keys())))
    print("Images in COCO file:")
    print(f"  {'id':>4} | {'void':^4} | {'#ann':>4} | file_name")
    print("  " + "─" * 70)
    for iid in ids:
        anns = ann_by_img.get(iid, [])
        cc = Counter(cats.get(a["category_id"], "?") for a in anns)
        fn = img_meta.get(iid, {}).get("file_name", "(no image record)")
        print(f"  {iid:>4} | {'YES' if 'Void' in cc else ' - ':^4} | {len(anns):>4} | {fn}")
        if anns:
            print("       " + "  ".join(f"{k}:{v}" for k, v in sorted(cc.items())))
    print("\nUse: --side-id <Void image id>  --top-id <top-view image id>")


# ╔══════════════════════════════════════════════════════════════════════════╗
# ║  MAIN EXTRACTION                                                         ║
# ╚══════════════════════════════════════════════════════════════════════════╝

def extract(coco_path: str, out_path: str,
            side_id=None, top_id=None,
            inner_r=INNER_R_MM, stone_r=STONE_R_MM, prong_r=PRONG_R_MM,
            log: StageLogger = None) -> dict:

    log = log or StageLogger("s1", LOG_DIR)
    coco = json.load(open(coco_path, "r", encoding="utf-8"))
    cats, ann_by_img = index_coco(coco)

    def anns_for(img_id, name):
        return [a for a in ann_by_img.get(img_id, [])
                if cats.get(a["category_id"], "").lower() == name.lower()]

    def has(img_id, name): return bool(anns_for(img_id, name))
    def first_seg(a):      return a["segmentation"][0]

    # ── View selection ────────────────────────────────────────────────────
    if side_id is None:
        side_id = next((i for i in ann_by_img if has(i, "Void")), None)
        if side_id is None:
            raise SystemExit("[s1] No 'Void' found. Run with --list to see image ids.")
        log.info(f"side = img{side_id}  (auto: has Void)")
    else:
        log.info(f"side = img{side_id}  (explicit)")

    if top_id is None:
        top_id = next((i for i in ann_by_img if i != side_id), side_id)
        log.info(f"top  = img{top_id}  (auto)")
    else:
        log.info(f"top  = img{top_id}  (explicit)")

    if not has(side_id, "Void"):
        raise SystemExit(f"[s1] side image {side_id} has no 'Void' polygon.")

    log.info(f"side {len(ann_by_img[side_id])} ann  |  top {len(ann_by_img[top_id])} ann")

    # ── Scale: Void circle fit (side view) ───────────────────────────────
    void_ann = anns_for(side_id, "Void")[0]
    vpts = poly_pts(first_seg(void_ann))
    cx, cy, R_px, kept = fit_circle_robust(vpts)
    scale_s = inner_r / R_px
    log.info(f"void centre=({cx:.0f},{cy:.0f})  R={R_px:.1f}px  scale_s={scale_s:.5f} mm/px")

    def side_xy(px, py):
        return (px - cx) * scale_s, (cy - py) * scale_s

    # ── Band radial thickness ─────────────────────────────────────────────
    outer_anns = (anns_for(side_id, "Full Ring")
                  or anns_for(side_id, "band")
                  or anns_for(side_id, "shank"))
    void_ymax = vpts[:, 1].max()
    if outer_anns:
        outer_ymax = max(poly_pts(first_seg(a))[:, 1].max() for a in outer_anns)
        thickness  = max((outer_ymax - void_ymax) * scale_s, BAND_MIN_THICKNESS_MM)
    else:
        thickness = 1.8
    outer_r = inner_r + thickness
    log.info(f"band thickness={thickness:.2f} mm  outer_r={outer_r:.2f}")

    # ── Top-view scale from centre-stone area ─────────────────────────────
    stone_top = anns_for(top_id, "center_stone")
    if stone_top:
        area_px = stone_top[0].get("area") or poly_area(first_seg(stone_top[0]))
        scale_t  = math.sqrt(math.pi * stone_r ** 2 / max(area_px, 1.0))
        tcx, tcy = poly_centroid(first_seg(stone_top[0]))
    else:
        scale_t  = scale_s
        tcx, tcy = 256.0, 256.0
    log.info(f"scale_t={scale_t:.5f} mm/px  top origin=({tcx:.0f},{tcy:.0f})")

    def top_xz(px, py):
        return (px - tcx) * scale_t, (tcy - py) * scale_t

    # ── Top-view band widths ───────────────────────────────────────────────
    band_top_anns = anns_for(top_id, "band") or anns_for(top_id, "shank")
    top_width_mm = bottom_width_mm = None
    if band_top_anns:
        bx0, by0, bx1, by1 = hull_bbox([first_seg(a) for a in band_top_anns])
        top_width_mm    = r4((bx1 - bx0) * scale_t)
        bottom_width_mm = r4((by1 - by0) * scale_t)

    # ── Build schema ──────────────────────────────────────────────────────
    schema = empty_schema()

    # ── shank.band ────────────────────────────────────────────────────────
    schema["shank"]["band"] = {
        "inner_radius_mm":  r4(inner_r),
        "thickness_mm":     r4(thickness),
        "outer_radius_mm":  r4(outer_r),
        "top_width_mm":     top_width_mm,
        "bottom_width_mm":  bottom_width_mm,
        "source": confidence(side=bool(outer_anns), top=bool(band_top_anns)),
    }
    log.ok(f"band  inner_r={inner_r}  thickness={thickness:.2f}")

    # ── shank.shoulder ────────────────────────────────────────────────────
    sh_side = anns_for(side_id, "shoulder")
    sh_top  = anns_for(top_id,  "shoulder")
    sh_height_mm = 0.0
    sh_y_top_mm  = outer_r

    if sh_side:
        sh_sorted = sorted(sh_side, key=lambda a: poly_centroid(first_seg(a))[0])

        def _sh_dims(ann):
            sx0, sy0, sx1, sy1 = poly_bbox(first_seg(ann))
            _, y_top_raw = side_xy(sx0, sy0)
            _, y_bot_raw = side_xy(sx0, sy1)
            y_bot = max(y_bot_raw, outer_r)
            y_top = y_top_raw
            h     = max(y_top - y_bot, 0.1)
            w     = (sx1 - sx0) * scale_s
            y_mid = (y_top + y_bot) / 2.0
            if y_bot_raw < outer_r:
                log.warn(f"shoulder y_bot clamped {y_bot_raw:.2f} -> {y_bot:.2f}")
            return {"y_top": y_top, "y_bot": y_bot, "y_mid": y_mid,
                    "height_mm": r4(h), "width_mm": r4(w)}

        dims_list    = [_sh_dims(a) for a in sh_sorted]
        left_dims    = dims_list[0]
        right_dims   = dims_list[-1]
        all_y_top    = max(d["y_top"] for d in dims_list)
        all_y_bot    = min(d["y_bot"] for d in dims_list)
        sh_y_top_mm  = all_y_top
        sh_height_mm = max(all_y_top - all_y_bot, 0.1)
        merged_y_mid = (all_y_top + all_y_bot) / 2.0
        sh_depth_mm  = r4((hull_bbox([first_seg(a) for a in sh_top])[3]
                           - hull_bbox([first_seg(a) for a in sh_top])[1]) * scale_t) \
                       if sh_top else None

        schema["shank"]["shoulder"] = {
            "exists":      True,
            "connects_to": "head",
            "position":    [0.0, r4(merged_y_mid), 0.0],
            "height_mm":   r4(sh_height_mm),
            "depth_mm":    sh_depth_mm,
            "left": {
                "position":  [r4(-left_dims["width_mm"] / 2.0), r4(left_dims["y_mid"]), 0.0],
                "height_mm": left_dims["height_mm"],
                "width_mm":  left_dims["width_mm"],
            },
            "right": {
                "position":  [r4(right_dims["width_mm"] / 2.0), r4(right_dims["y_mid"]), 0.0],
                "height_mm": right_dims["height_mm"],
                "width_mm":  right_dims["width_mm"],
            },
            "source": confidence(side=True, top=bool(sh_top)),
        }
        log.ok(f"shoulder  y_mid={merged_y_mid:.2f}  h={sh_height_mm:.2f}  ann={len(sh_side)}")

    # ── head.center_stone ─────────────────────────────────────────────────
    stone_side = anns_for(side_id, "center_stone")
    sx_t = sz = 0.0
    half_x = half_z = stone_r
    stone_h = stone_r
    sy = inner_r + thickness + stone_r   # fallback

    if stone_top:
        x0, y0, x1, y1 = poly_bbox(first_seg(stone_top[0]))
        half_x = (x1 - x0) / 2.0 * scale_t
        half_z = (y1 - y0) / 2.0 * scale_t
        sx_t, sz = top_xz(tcx, tcy)

    if stone_side:
        scx_px, scy_px = poly_centroid(first_seg(stone_side[0]))
        sx_s, sy = side_xy(scx_px, scy_px)
        stone_h  = stone_side[0]["bbox"][3] * scale_s
        sx       = (sx_s + 2.0 * sx_t) / 3.0
    else:
        sx = sx_t

    schema["head"]["center_stone"] = {
        "shape":     "round",
        "position":  [r4(sx), r4(sy), r4(sz)],
        "radius_mm": r4(stone_r),
        "half_x_mm": r4(half_x),
        "half_z_mm": r4(half_z),
        "height_mm": r4(stone_h),
        "source":    confidence(side=bool(stone_side), top=bool(stone_top)),
    }
    log.ok(f"center_stone  pos=({sx:.2f},{sy:.2f},{sz:.2f})  h={stone_h:.2f}")

    # ── head.prongs ───────────────────────────────────────────────────────
    p_top  = anns_for(top_id,  "Prong")
    p_side = anns_for(side_id, "Prong")
    prong_y = (float(np.mean([side_xy(*poly_centroid(first_seg(a)))[1] for a in p_side]))
               if p_side else sy + stone_h * 0.3)

    prong_positions = []
    if len(p_top) >= 4:
        OFF = 0.25
        corners = [(-half_x - OFF, half_z + OFF), (half_x + OFF, half_z + OFF),
                   (-half_x - OFF, -half_z - OFF), (half_x + OFF, -half_z - OFF)]
        raw = [top_xz(*poly_centroid(first_seg(a))) for a in p_top]
        used = set()
        for i in range(min(len(raw), 4)):
            j = min((k for k in range(4) if k not in used),
                    key=lambda k: math.hypot(raw[i][0]-corners[k][0], raw[i][1]-corners[k][1]))
            used.add(j)
            prong_positions.append([r4(corners[j][0]), r4(prong_y), r4(corners[j][1])])
    else:
        for a in p_top:
            px, pz = top_xz(*poly_centroid(first_seg(a)))
            prong_positions.append([r4(px), r4(prong_y), r4(pz)])

    schema["head"]["prongs"] = {
        "count":     len(p_top) or len(p_side),
        "positions": prong_positions,
        "radius_mm": prong_r,
        "height_mm": r4(stone_h * 0.3),
        "source":    confidence(side=bool(p_side), top=bool(p_top)),
    }
    log.ok(f"prongs  count={len(p_top) or len(p_side)}  Y={prong_y:.2f}")

    # ── head.gallery ──────────────────────────────────────────────────────
    g_side = anns_for(side_id, "gallery")
    stone_base = sy - stone_h * 0.5
    if g_side:
        gx0, gy0, gx1, gy1 = hull_bbox([first_seg(a) for a in g_side])
        _, g_y_top_raw = side_xy(gx0, gy0)
        _, g_y_bot_raw = side_xy(gx0, gy1)
        g_y_bot = max(g_y_bot_raw, outer_r)
        g_y_top = min(g_y_top_raw, stone_base)
        if g_y_top <= g_y_bot:
            g_y_top = g_y_bot + 0.3
        g_y_mid = (g_y_top + g_y_bot) / 2.0
        if g_y_bot_raw < outer_r or g_y_top_raw > stone_base:
            log.warn(f"gallery span clamped [{g_y_bot_raw:.2f},{g_y_top_raw:.2f}] "
                     f"-> [{g_y_bot:.2f},{g_y_top:.2f}]")
        schema["head"]["gallery"] = {
            "exists":           True,
            "position":         [0.0, r4(g_y_mid), 0.0],
            "height_mm":        r4(g_y_top - g_y_bot),
            "width_mm":         r4((gx1 - gx0) * scale_s),
            "connects_to_head": True,
            "connects_to_band": True,
            "source":           confidence(side=True, top=False),
        }
        log.ok(f"gallery  y_mid={g_y_mid:.2f}  ann={len(g_side)}")
    else:
        # Infer thin gallery from prong base
        inferred_g_y = (outer_r + prong_y) / 2.0
        schema["head"]["gallery"] = {
            "exists":           True,
            "position":         [0.0, r4(inferred_g_y), 0.0],
            "height_mm":        0.3,
            "width_mm":         None,
            "connects_to_head": True,
            "connects_to_band": True,
            "source":           confidence(side=False, top=False, inferred=True),
        }
        log.warn(f"gallery not annotated — inferred at y={inferred_g_y:.2f}")

    # ── head.bridge ───────────────────────────────────────────────────────
    b_side = anns_for(side_id, "bridge")
    if b_side:
        ba             = b_side[0]
        bcx_px, bcy_px = poly_centroid(first_seg(ba))
        _, b_y_raw     = side_xy(bcx_px, bcy_px)
        b_y            = max(b_y_raw, outer_r)
        if b_y_raw < outer_r:
            log.warn(f"bridge y clamped {b_y_raw:.2f} -> {b_y:.2f}")
        schema["head"]["bridge"] = {
            "exists":   True,
            "position": [0.0, r4(b_y), 0.0],
            "width_mm": r4(ba["bbox"][2] * scale_s),
            "height_mm": r4(ba["bbox"][3] * scale_s),
            "connects": ["gallery_left", "gallery_right"],
            "source":   confidence(side=True, top=False),
        }
        log.ok(f"bridge  y={b_y:.2f}")

    # ── head.halo ─────────────────────────────────────────────────────────
    h_side = anns_for(side_id, "halo")
    h_top  = anns_for(top_id,  "halo")
    if h_side or h_top:
        if h_top:
            hx0, hy0, hx1, hy1 = hull_bbox([first_seg(a) for a in h_top])
            half_hx = (hx1 - hx0) / 2.0 * scale_t
            half_hz = (hy1 - hy0) / 2.0 * scale_t
        else:
            half_hx = half_x + 1.2
            half_hz = half_z + 1.2
        if h_side:
            hsx0, hsy0, hsx1, hsy1 = hull_bbox([first_seg(a) for a in h_side])
            _, h_y_top = side_xy(hsx0, hsy0)
            _, h_y_bot = side_xy(hsx0, hsy1)
            h_y_mid = (h_y_top + h_y_bot) / 2.0
            frame_h = abs(h_y_top - h_y_bot)
        else:
            h_y_mid = sy - stone_h * 0.2
            frame_h = 1.2
        schema["head"]["halo"] = {
            "position":        [r4(sx), r4(h_y_mid), r4(sz)],
            "half_x_mm":       r4(half_hx),
            "half_z_mm":       r4(half_hz),
            "frame_height_mm": r4(frame_h),
            "surrounds":       "center_stone",
            "source":          confidence(side=bool(h_side), top=bool(h_top)),
        }
        log.ok(f"halo  y_mid={h_y_mid:.2f}")

    # ── shank.side_stones ─────────────────────────────────────────────────
    ss_side = anns_for(side_id, "side_stones")
    ss_top  = anns_for(top_id,  "side_stones")
    if ss_side or ss_top:
        ss_y_mid = ss_h = 0.0
        if ss_side:
            _, ssy0, _, ssy1 = hull_bbox([first_seg(a) for a in ss_side])
            _, ss_y_top_raw = side_xy(0, ssy0)
            _, ss_y_bot_raw = side_xy(0, ssy1)
            ss_y_top = min(ss_y_top_raw, sh_y_top_mm if sh_height_mm > 0 else ss_y_top_raw)
            ss_y_bot = max(ss_y_bot_raw, outer_r)
            ss_y_mid = (ss_y_top + ss_y_bot) / 2.0
            ss_h_raw = abs(ss_y_top - ss_y_bot)
            ss_h     = min(ss_h_raw, sh_height_mm) if sh_height_mm > 0 else ss_h_raw
        schema["shank"]["side_stones"] = {
            "exists":           True,
            "position":         [0.0, r4(ss_y_mid), 0.0],
            "vertical_span_mm": r4(ss_h),
            "stone_radius_mm":  0.55,
            "placement":        "band_surface",
            "source":           confidence(side=bool(ss_side), top=bool(ss_top)),
        }
        log.ok(f"side_stones  y_mid={ss_y_mid:.2f}")

    # ── metadata ──────────────────────────────────────────────────────────
    from utils.schema import presence, detect_topology
    schema["metadata"] = {
        "side_view_id":         side_id,
        "top_view_id":          top_id,
        "scale_side_mm_per_px": r4(scale_s),
        "scale_top_mm_per_px":  r4(scale_t),
        "inner_radius_mm":      r4(inner_r),
        "void_centre_px":       [r4(cx), r4(cy)],
        "void_radius_px":       r4(R_px),
        "ring_topology":        detect_topology(schema),
        "components_found":     presence(schema),
        "schema_version":       "5.0",
        "stage":                "s1_extract",
    }

    save(schema, out_path)
    log.ok(f"written → {out_path}")
    log.info(f"topology: {schema['metadata']['ring_topology']}")
    return schema


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Stage 1 — COCO → hierarchical 3D JSON")
    ap.add_argument("--coco",    default="_annotations.coco.json")
    ap.add_argument("--out",     default=f"{JSON_DIR}/s1_components.json")
    ap.add_argument("--side-id", type=int, default=None)
    ap.add_argument("--top-id",  type=int, default=None)
    ap.add_argument("--inner-r", type=float, default=INNER_R_MM)
    ap.add_argument("--stone-r", type=float, default=STONE_R_MM)
    ap.add_argument("--prong-r", type=float, default=PRONG_R_MM)
    ap.add_argument("--list",    action="store_true")
    a = ap.parse_args()

    if a.list:
        list_images(json.load(open(a.coco, encoding="utf-8")))
    else:
        log = StageLogger("s1", LOG_DIR)
        extract(a.coco, a.out, a.side_id, a.top_id,
                a.inner_r, a.stone_r, a.prong_r, log)