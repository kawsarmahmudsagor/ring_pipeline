# utils/geometry.py
"""Shared geometry helpers used across pipeline stages."""

import math
import numpy as np


def poly_pts(flat):
    return np.array(flat, dtype=float).reshape(-1, 2)

def poly_centroid(flat):
    return poly_pts(flat).mean(axis=0)

def poly_bbox(flat):
    p = poly_pts(flat)
    return p[:, 0].min(), p[:, 1].min(), p[:, 0].max(), p[:, 1].max()

def hull_bbox(segs):
    p = np.vstack([poly_pts(s) for s in segs])
    return p[:, 0].min(), p[:, 1].min(), p[:, 0].max(), p[:, 1].max()

def poly_area(flat):
    p = poly_pts(flat)
    x, y = p[:, 0], p[:, 1]
    return 0.5 * abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1)))

def fit_circle(P):
    """Algebraic (Kasa) circle fit. Returns (cx, cy, R)."""
    x, y = P[:, 0], P[:, 1]
    A = np.c_[x, y, np.ones(len(x))]
    a, b, c = np.linalg.lstsq(A, x ** 2 + y ** 2, rcond=None)[0]
    cx, cy = a / 2.0, b / 2.0
    return cx, cy, math.sqrt(max(c + cx ** 2 + cy ** 2, 1e-9))

def fit_circle_robust(P, iters=3, keep_pct=75):
    """Circle fit with iterative outlier rejection."""
    Q = P.copy()
    cx, cy, R = fit_circle(Q)
    for _ in range(iters):
        res = np.abs(np.hypot(Q[:, 0] - cx, Q[:, 1] - cy) - R)
        keep = res < np.percentile(res, keep_pct)
        if keep.sum() < 6:
            break
        Q = Q[keep]
        cx, cy, R = fit_circle(Q)
    return cx, cy, R, len(Q)

def r4(v):
    """Round to 4 decimal places."""
    return round(float(v), 4)

def confidence(side: bool, top: bool, inferred: bool = False) -> dict:
    """Build a source/confidence block."""
    if inferred:
        conf = 0.4
    elif side and top:
        conf = 1.0
    elif side:
        conf = 0.8
    elif top:
        conf = 0.6
    else:
        conf = 0.4
    return {"side_view": side, "top_view": top, "confidence": round(conf, 2)}