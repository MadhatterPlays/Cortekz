"""PDF (or image) page access. All coordinates in the app are "page points" as displayed (rotation applied)."""
import threading
import warnings
from functools import lru_cache

import numpy as np

warnings.filterwarnings("ignore", category=FutureWarning)
import pymupdf  # noqa: E402

LOCK = threading.RLock()  # MuPDF is not thread-safe


@lru_cache(maxsize=8)
def _page(path, index):
    doc = pymupdf.open(path)
    if not doc.is_pdf:  # PNG/JPG upload: wrap as a PDF page
        doc = pymupdf.open("pdf", doc.convert_to_pdf())
    page = doc[index]
    return doc, page, page.get_displaylist()


def page_count(path):
    with LOCK:
        doc = pymupdf.open(path)
        return len(doc)


def page_size(path, index=0):
    with LOCK:
        r = _page(path, index)[1].rect
        return r.width, r.height


def pixmap(path, index, scale, clip=None):
    with LOCK:
        _, page, dl = _page(path, index)
        rect = pymupdf.Rect(*clip) if clip else page.rect
        return dl.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False, clip=rect)


def png(path, index, scale, clip=None):
    return pixmap(path, index, scale, clip).tobytes("png")


def image(path, index, scale, clip=None):
    """RGB numpy array."""
    p = pixmap(path, index, scale, clip)
    return np.frombuffer(p.samples, np.uint8).reshape(p.height, p.width, p.n)[:, :, :3].copy()


def words(path, index):
    """PDF text layer as lines: [(text, (x0,y0,x1,y1), vertical)], or [] if there is none."""
    with LOCK:
        _, page, _ = _page(path, index)
        m = page.rotation_matrix
        out = []
        for b in page.get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                t = "".join(s["text"] for s in ln["spans"]).strip()
                if t:
                    r = pymupdf.Rect(ln["bbox"]) * m
                    r.normalize()
                    d = pymupdf.Point(ln["dir"]) * pymupdf.Matrix(m.a, m.b, m.c, m.d, 0, 0)
                    out.append((t, tuple(r), abs(d.y) > abs(d.x)))
        return out


def subpaths(path, index):
    """Vector outlines flattened to point lists, in displayed coordinates."""
    with LOCK:
        _, page, _ = _page(path, index)
        m = page.rotation_matrix
        drawings = page.get_drawings()
    P = pymupdf.Point
    out = []
    for d in drawings:
        cur = []
        for it in d["items"]:
            k = it[0]
            if k == "re":
                r = it[1]
                out.append([r.tl, r.tr, r.br, r.bl, r.tl])
                continue
            if k == "qu":
                q = it[1]
                out.append([q.ul, q.ur, q.lr, q.ll, q.ul])
                continue
            if k == "l":
                seg = [it[1], it[2]]
            else:  # cubic bezier
                a, b, c, e = it[1:5]
                seg = [P(*(((1 - t) ** 3) * np.array(a) + 3 * (1 - t) ** 2 * t * np.array(b)
                           + 3 * (1 - t) * t * t * np.array(c) + t ** 3 * np.array(e))) for t in (0, .25, .5, .75, 1)]
            if cur and abs(cur[-1] - seg[0]) < 0.05:
                cur += seg[1:]
            else:
                if len(cur) > 1:
                    out.append(cur)
                cur = seg
        if len(cur) > 1:
            if d.get("closePath"):
                cur.append(cur[0])
            out.append(cur)
    return [np.array([tuple(p * m) for p in s], float) for s in out]
