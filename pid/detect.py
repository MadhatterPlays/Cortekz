"""Find instrument symbols (circle / square / diamond outlines) from geometry alone.

Two detectors feed one list:
  vector  exact outlines from the PDF's own paths, when the PDF is CAD-exported
  raster  "perimeter coverage": slide each outline over the ink and keep places where the outline is
          inked but the rings just inside and outside it are not. Works on scans.
Nothing here knows about any particular drawing; sizes are relative to the page.
"""
import re

import cv2
import numpy as np

from . import render

MIN_D, MAX_D = 0.0065, 0.032  # symbol size as a fraction of the page's long edge
RASTER_LONG = 4000


def _classify(pts, lo, hi):
    if len(pts) < 5:
        return None
    x0, y0 = pts.min(0)
    x1, y1 = pts.max(0)
    w, h = x1 - x0, y1 - y0
    if not (lo <= w <= hi and lo <= h <= hi) or abs(w - h) > 0.08 * max(w, h):
        return None
    if np.hypot(*(pts[0] - pts[-1])) > 0.06 * w:
        return None
    c = np.array([(x0 + x1) / 2, (y0 + y1) / 2])
    r = (w + h) / 4
    v = np.abs(pts - c) / r
    rad = np.hypot(v[:, 0], v[:, 1])
    if len(pts) >= 9 and np.all(np.abs(rad - 1) < 0.06):
        return "circle", c, r
    if np.all(np.abs(v.max(1) - 1) < 0.06) and np.any(v.min(1) > 0.9):
        return "square", c, r
    if np.all(np.abs(v.sum(1) - 1) < 0.08):
        return "diamond", c, r
    return None


def vector_shapes(path, index, lo=MIN_D):
    W, H = render.page_size(path, index)
    L = max(W, H)
    out = []
    for pts in render.subpaths(path, index):
        k = _classify(pts, lo * L, MAX_D * L)
        if k:
            out.append((k[0], float(k[1][0]), float(k[1][1]), float(k[2]), 1.0))
    return out


def _outline(kind, r, size, thick=1):
    k = np.zeros((size, size), np.uint8)
    c = size // 2
    if r > 0:
        if kind == "circle":
            cv2.circle(k, (c, c), r, 1, thick)
        elif kind == "square":
            cv2.rectangle(k, (c - r, c - r), (c + r, c + r), 1, thick)
        else:
            cv2.polylines(k, [np.array([[c, c - r], [c + r, c], [c, c + r], [c - r, c]])], True, 1, thick)
    return k.astype(np.float32)


def raster_shapes(path, index, min_cov=0.88):
    W, H = render.page_size(path, index)
    s = RASTER_LONG / max(W, H)
    g = cv2.cvtColor(render.image(path, index, s), cv2.COLOR_RGB2GRAY)
    ink = (g < 170).astype(np.uint8)
    fat = cv2.dilate(ink, np.ones((3, 3), np.uint8)).astype(np.float32)
    thin = ink.astype(np.float32)
    lo, hi = int(MIN_D * RASTER_LONG / 2), int(MAX_D * RASTER_LONG / 2)
    out = []
    for kind in ("circle", "square", "diamond"):
        best = np.zeros(ink.shape, np.float32)
        rad = np.zeros(ink.shape, np.uint8)
        for r in range(lo, hi + 1):
            size = 2 * (r + 5) + 1
            ring = _outline(kind, r, size)
            gap = max(3, r // 7)
            quiet = _outline(kind, r - gap, size)
            cov = cv2.filter2D(fat, -1, ring / ring.sum(), borderType=cv2.BORDER_CONSTANT)
            q = cv2.filter2D(thin, -1, quiet / quiet.sum(), borderType=cv2.BORDER_CONSTANT)
            score = np.where(cov >= min_cov, cov - 0.8 * q, 0)
            m = score > best
            best[m] = score[m]
            rad[m] = r
        peak = (best >= 0.62) & (best == cv2.dilate(best, np.ones((15, 15), np.uint8)))
        n, _, _, cent = cv2.connectedComponentsWithStats(peak.astype(np.uint8))
        for i in range(1, n):
            x, y = int(round(cent[i][0])), int(round(cent[i][1]))
            if best[y, x] > 0:
                out.append((kind, x / s, y / s, rad[y, x] / s, float(best[y, x])))
    return out


def _nms(shapes, tol=0.35):
    keep = []
    for sh in sorted(shapes, key=lambda t: -t[4]):
        if not any(k[0] == sh[0] and np.hypot(k[1] - sh[1], k[2] - sh[2]) < tol * max(k[3], sh[3])
                   and abs(k[3] - sh[3]) < 0.25 * k[3] for k in keep):
            keep.append(sh)
    return keep


def plain_circles(path, index, symbols, taken):
    """Empty circles, down to small drain-valve size: used to place valves and to spot missed ones."""
    out = [{"cx": s["cx"], "cy": s["cy"], "r": s["r"]} for s in symbols
           if s["shapes"] == ["circle"] and s["ink"] < .02 and (s["cx"], s["cy"]) not in taken]
    floor = MIN_D * max(render.page_size(path, index)) / 2
    small = [v for v in _nms(vector_shapes(path, index, .0035)) if v[0] == "circle" and v[3] < floor]
    return out + [{"cx": v[1], "cy": v[2], "r": v[3]} for v in small]


def _covered(ink, X, Y, R, kind):
    n = 2 * int(R) + 13
    x, y = int(round(X)) - n // 2, int(round(Y)) - n // 2
    if x < 0 or y < 0 or x + n > ink.shape[1] or y + n > ink.shape[0]:
        return False
    fat = cv2.dilate(ink[y:y + n, x:x + n].astype(np.uint8), np.ones((3, 3), np.uint8))
    return max(fat[_outline(kind, int(round(R)) + d, n)[:n, :n] > 0].mean() for d in (-2, -1, 0, 1)) > .9


def bubbles(symbols, texts):
    """Keep the outlines that hold tag-like text and share the sheet's usual bubble size."""
    out = []
    for s in symbols:
        if s["shapes"] == ["circle"] and s["ink"] < .02:
            continue  # an empty circle: a ball valve or a pilot
        inside = [t for t in texts if not t["vertical"]
                  and abs((t["bbox"][0] + t["bbox"][2]) / 2 - s["cx"]) < .55 * s["r"]
                  and abs((t["bbox"][1] + t["bbox"][3]) / 2 - s["cy"]) < .75 * s["r"]
                  and t["bbox"][2] - t["bbox"][0] < 2.1 * s["r"] and t["bbox"][3] - t["bbox"][1] < 1.1 * s["r"]]
        inside.sort(key=lambda t: t["bbox"][1])
        s["texts"] = [t["text"].upper() for t in inside]
        letters = [t for t in s["texts"] if re.fullmatch(r"[A-Z]{1,5}", t)]
        nums = [t for t in s["texts"] if re.search(r"\d{2,}", t)]
        joined = [t for t in s["texts"] if re.fullmatch(r"[A-Z]{1,5}[- ]?\d{2,}[A-Z]?", t)]
        s["ocr_tag"] = (f"{letters[0]}-{nums[0]}" if letters and nums else joined[0] if joined else "")
        s["_n"] = 2 if s["ocr_tag"] else 1 if letters or nums else 0
        out.append(s)
    full = sorted(s["r"] for s in out if s["_n"] == 2)
    if len(full) >= 3:
        mid = full[len(full) // 2]
        out = [s for s in out if .7 * mid < s["r"] < 1.4 * mid]
    raster = [s for s in out if s["detector"] == "raster"]
    keep = [s for s in out if s["detector"] == "vector"]
    for s in sorted(raster, key=lambda s: (-s["_n"], -len(s["shapes"]), -s["r"])):
        if s["shapes"] == ["square"]:
            continue  # table cells and title blocks, not a bubble
        if s["_n"] and not any(np.hypot(k["cx"] - s["cx"], k["cy"] - s["cy"]) < .6 * max(k["r"], s["r"]) for k in keep):
            keep.append(s)
    # An unread vector outline is only worth sending on when it has the usual size.
    if len(full) >= 3:
        keep = [s for s in keep if s["_n"] or .8 * mid < s["r"] < 1.25 * mid]
    keep.sort(key=lambda s: (round(s["cy"] / 40), s["cx"]))
    for i, s in enumerate(keep):
        s.pop("_n")
        s["id"] = i + 1
    return keep


def find_symbols(path, index, mode="auto"):
    """Returns symbols: {shapes, bbox, cx, cy, r, midline, through_line, detector, has_text}."""
    vec = vector_shapes(path, index) if mode != "raster" else []
    # Vector outlines are exact, so raster only runs when the PDF gives few of them (scan, or exploded CAD).
    ras = raster_shapes(path, index) if mode == "raster" or len(vec) < 8 else []
    shapes = [(*v, "vector") for v in _nms(vec)]
    for r in _nms(ras):
        if not any(v[0] == r[0] and np.hypot(v[1] - r[1], v[2] - r[2]) < 0.35 * v[3] for v in shapes):
            shapes.append((*r, "raster"))
    # Concentric shapes (circle in square, diamond in square) are one symbol.
    shapes.sort(key=lambda t: -t[3])
    groups = []
    for sh in shapes:
        for g in groups:
            if np.hypot(g[0][1] - sh[1], g[0][2] - sh[2]) < 0.15 * g[0][3] and sh[3] > 0.7 * g[0][3]:
                g.append(sh)
                break
        else:
            groups.append([sh])
    W, H = render.page_size(path, index)
    s = RASTER_LONG / max(W, H)
    gray = cv2.cvtColor(render.image(path, index, s), cv2.COLOR_RGB2GRAY)
    ink = gray < 170
    out = []
    for g in groups:
        _, cx, cy, r, _, det = g[0]
        X, Y, R = cx * s, cy * s, r * s
        ys, xs = int(max(0, Y - .55 * R)), int(max(0, X - .55 * R))
        inner = ink[ys:int(Y + .55 * R), xs:int(X + .55 * R)]
        if inner.size == 0:
            continue
        # Text leaves ink away from the centre line; a plain valve ball does not.
        k = max(1, inner.shape[0] // 8)
        c = inner.shape[0] // 2
        off = np.concatenate([inner[:c - k], inner[c + k:]])
        band = ink[max(0, int(Y) - 2):int(Y) + 3]
        x0, x1 = int(X - .8 * R), int(X + .8 * R)
        mid = band[:, max(0, x0):x1].mean(1).max() if x1 > x0 else 0
        beyond = [band[:, max(0, int(a)):max(0, int(b))] for a, b in
                  ((X - 1.25 * R, X - 1.08 * R), (X + 1.08 * R, X + 1.25 * R))]
        through = all(b.size and b.mean(1).max() > .9 for b in beyond)
        # CAD often draws an inscribed outline as loose segments, so test for it on the pixels.
        kinds = {t[0] for t in g}
        if "square" in kinds and len(kinds) == 1:
            for kind in ("circle", "diamond"):
                if _covered(ink, X, Y, R, kind):
                    kinds.add(kind)
                    break
        out.append({"shapes": sorted(kinds), "cx": cx, "cy": cy, "r": r,
                    "bbox": [cx - r, cy - r, cx + r, cy + r], "midline": bool(mid > .9),
                    "through_line": bool(through), "detector": det, "ink": round(float(off.mean()), 3)})
    return out


def symbol_meaning(sym):
    """ISA-5.1 meaning of the outline."""
    sh = set(sym["shapes"])
    if "square" in sh and "circle" in sh:
        return "DCS / shared display"
    if "square" in sh and "diamond" in sh:
        return "PLC / safety logic"
    if sh == {"diamond"}:
        return "Interlock logic"
    if sh == {"circle"}:
        # A pipe or signal drawn straight through a field bubble looks like the control-room bar.
        return "Panel / control room" if sym["midline"] and not sym["through_line"] else "Field"
    return ""
