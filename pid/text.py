"""Text with positions: the PDF text layer when present, otherwise local OCR (horizontal and vertical)."""
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

import cv2
import numpy as np

from . import render

WORKERS = max(1, min(4, (os.cpu_count() or 2) // 2))
_local = threading.local()


def engine():
    """One OCR engine per worker thread, two CPU threads each: faster than one engine using every core."""
    if not hasattr(_local, "ocr"):
        import logging
        from rapidocr_onnxruntime import RapidOCR
        logging.getLogger("RapidOCR").setLevel(logging.ERROR)
        _local.ocr = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
    return _local.ocr


def _tile_boxes(w, h, size, overlap):
    def starts(n):
        if n <= size:
            return [0]
        k = int(np.ceil((n - overlap) / (size - overlap)))
        return [round(i * (n - size) / (k - 1)) for i in range(k)]
    return [(x, y, min(w, x + size), min(h, y + size)) for y in starts(h) for x in starts(w)]


def _iou_small(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0
    return w * h / max(1e-6, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))


def _read_tile(img, box, vertical, s):
    x0, y0, x1, y1 = box
    tile, out = img[y0:y1, x0:x1], []
    res, _ = engine()(cv2.rotate(tile, cv2.ROTATE_90_CLOCKWISE) if vertical else tile, use_cls=False)
    for quad, txt, score in res or []:
        q = np.array(quad)
        a, b = q.min(0), q.max(0)
        if vertical:  # undo the clockwise turn
            a, b = (a[1], tile.shape[0] - b[0]), (b[1], tile.shape[0] - a[0])
        page = [(a[0] + x0) / s, (a[1] + y0) / s, (b[0] + x0) / s, (b[1] + y0) / s]
        w, h = page[2] - page[0], page[3] - page[1]
        shape_ok = h > w * 1.3 and len(txt.strip()) >= 3 if vertical else w >= h * .7
        cut = (a[0] <= 2 and x0 > 0) or (a[1] <= 2 and y0 > 0) or (b[0] >= tile.shape[1] - 2 and x1 < img.shape[1]) \
            or (b[1] >= tile.shape[0] - 2 and y1 < img.shape[0])
        if txt.strip() and score > .5 and shape_ok:
            out.append({"text": txt.strip(), "bbox": page, "vertical": vertical, "score": float(score),
                        "_rank": float(score) + .02 * len(txt) - (1 if cut else 0)})
    return out


def read_page(path, index, progress=lambda f: None):
    layer = render.words(path, index)
    if len(layer) >= 25:
        return [{"id": f"t{i}", "text": t, "bbox": [round(v, 1) for v in b], "vertical": v, "score": 1.0}
                for i, (t, b, v) in enumerate(layer)], "text layer"
    W, H = render.page_size(path, index)
    s = 6600 / max(W, H)
    img = render.image(path, index, s)
    found = []
    boxes = _tile_boxes(img.shape[1], img.shape[0], 1300, 260)
    jobs = [(box, v) for box in boxes for v in (False, True) if (img[box[1]:box[3], box[0]:box[2]] < 170).mean() > .0005]
    with ThreadPoolExecutor(WORKERS) as ex:
        futures = [ex.submit(_read_tile, img, box, v, s) for box, v in jobs]
        for n, f in enumerate(as_completed(futures)):
            found += f.result()
            progress((n + 1) / len(jobs))
    found.sort(key=lambda f: (f["bbox"], f["text"]))  # same result whatever order the tiles finish in
    keep = []
    for f in sorted(found, key=lambda f: -f["_rank"]):
        if not any(_iou_small(f["bbox"], k["bbox"]) > .5 for k in keep):
            keep.append(f)
    keep.sort(key=lambda f: (round(f["bbox"][1] / 10), f["bbox"][0]))
    return [{"id": f"t{i}", "text": f["text"], "bbox": [round(float(v), 1) for v in f["bbox"]],
             "vertical": f["vertical"], "score": round(f["score"], 3)} for i, f in enumerate(keep)], "OCR"
