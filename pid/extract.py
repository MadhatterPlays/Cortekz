"""The reading pipeline.

  local     outlines (geometry) + text (PDF layer or OCR)
  pass A    numbered crops of each outline -> tag.     Location is already known.
            the same for valve-like circles (type, size) and for line numbers and valve tags (text only)
  pass B    overlapping tiles -> everything else, plus a second reading of the bubbles
  merge     the readers vote; confidence is their agreement, not a model's self-rating. Tiles are given the OCR
            text so they can cite positions, so a tile that repeats OCR is never counted as a second opinion:
            bubble text is withheld from tiles, and labels are judged against the unprompted crop reading
  pass C    only the disagreements are re-read alone at high zoom, without seeing earlier answers
  pass D    whole sheet + extracted rows -> service, from/to, sheet details
"""
import difflib
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

import cv2
import numpy as np

from . import detect, isa, llm, render, text

STR = {"type": "string"}
BOX = {"type": "array", "items": {"type": "integer"}, "description": "[x0,y0,x1,y1] in pixels of this image, tight around the symbol"}
IDS = {"type": "array", "items": STR, "description": "ids of the TEXT items this was read from"}


def obj(**p):
    return {"type": "object", "properties": p}


def arr(**p):
    return {"type": "array", "items": obj(**p)}


CROP_SYSTEM = """You read instrument tags from piping and instrumentation diagrams (P&IDs).
You get one contact sheet of numbered cells. Each cell is centred on one outline (circle, square or diamond) found by geometry.
For every cell number report what is written INSIDE the centred outline: the function letters (upper part) and the loop number (lower part), including any suffix or prefix.
Lines often cross the text; read through them. A diamond with a single vertical stroke above a number is the interlock letter "I".
Neighbouring outlines may show at the edge of a cell: ignore them.
Set is_instrument to false if the centred outline is not an instrument or logic symbol (for example a valve body, an actuator, a table cell, a note or revision marker).
If a character cannot be read, put "?" in its place. Never guess from what would be usual."""

CROP_SCHEMA = obj(cells=arr(cell={"type": "integer"}, letters=STR, number=STR, is_instrument={"type": "boolean"}))

TILE_RULES = """You are a process engineer taking lists off a piping and instrumentation diagram (P&ID).
You get one tile of a larger sheet, and TEXT: strings found on this tile with ids and pixel positions. TEXT comes from OCR and can be wrong or missing; trust the image over it.
Report only what is visible on this tile. Do not infer items that should exist. Leave a field "" when the drawing does not show it. Copy TBA, TBC and HOLD exactly as drawn.
Skip an item if the tile edge cuts through its symbol; the neighbouring tile overlaps and will have it.

"""
UNSURE = """unsure = true whenever the text or symbol type is not clear."""

SYMBOL_SYSTEM = TILE_RULES + """instruments: every bubble (circle, circle in square, diamond, diamond in square, hexagon). tag = LETTERS-NUMBER, for example the letters XX over 123 give XX-123.
valves: every valve symbol, tagged or not, including small drain, vent and instrument isolation valves. Two triangles meeting = gate or globe family; with a filled ball in the middle = globe; a circle between two bars or in a bow-tie = ball; a Z or N shape or flap = check; angled body with a spring = relief. dome actuator = control valve; box or piston actuator = on/off shutdown or blowdown.
  Two triangles alone = gate; with an empty circle between them = ball; with a filled circle between them = globe; with a domed top = diaphragm or control. Use other when the symbol fits none of these.
  Empty circles sitting between bars on a pipe are ball valves, not instruments.
  lock: LO, LC, NO, NC, CSO or CSC when written beside the valve. fail_position: FC, FO or FL when written. size: as written beside it. line_number: only if the line's number is evident on this tile.
specials: reducers, spectacle blinds, spacers, orifice plates, strainers, blind flanges, spec breaks, vents, vortex breakers. No valves, no nozzles or manways. Pairs of short bars beside a valve or nozzle are flanges: do not report them.
""" + UNSURE

LABEL_SYSTEM = TILE_RULES + """lines: every pipe line number label, copied in full, once for each label. Split it into size, service_code, unit, sequence, spec, insulation where the parts are clear.
equipment: vessels, pumps, exchangers, compressors, tanks, filters, with a tag. No valves or instruments. Also include one for each equipment data table; put table values in details as "NAME: value; NAME: value".
nozzles: nozzle and manway marks on equipment (source "drawing"), including small marks beside instrument connections, which can touch a valve symbol, and each row of a nozzle table (source "table").
connectors: off-page connector arrows. text = destination or origin, drawing_ref = drawing number inside the arrow or "".
""" + UNSURE

VALVE_TYPES = ["ball", "gate", "globe", "check", "butterfly", "needle", "plug", "diaphragm", "control", "shutdown", "blowdown", "relief", "other"]
VALVE_SYSTEM = """You read valve symbols on piping and instrumentation diagrams (P&IDs).
You get one contact sheet of numbered cells. Each cell is centred on one symbol. For every cell number describe the CENTRED symbol only, then name it.
shape: first say in a few words what is drawn: triangles or not, empty or filled circle, what is inside it, bars, dome, hook.
valve_type, from the shape:
  ball: an empty circle between bars, or an empty circle between two triangles. The pipe line is often drawn straight through the circle, along the pipe direction: that is still a ball valve.
  butterfly: only when a disc line inside is clearly SLANTED against the pipe direction, or a dot sits on a disc between two bars. Never for a line that runs along the pipe.
  gate: two triangles tip to tip, open or filled in, with nothing at the middle or only a bar.
  globe: two triangles with a FILLED circle at the middle.
  diaphragm: two triangles or a crossed box under a dome that touches the body, without a stem.
  control: a body with a stem up to a dome. shutdown or blowdown: a body with a stem up to a box or piston.
  check: a Z or N shape, a flap, or one triangle or arrow against a bar. relief: an angled body with a spring.
  other: anything that fits none of these, such as a circle with a cross in it.
is_valve = false if the centred symbol is not a valve: a pilot or actuator, an instrument, a letter O or a digit, a pipe junction dot, a legend item.
size: the size written beside this valve, copied exactly (for example 2" or TBA), or "" if none is beside it. Another symbol's size may be near: take the one that belongs to the centred valve.
lock: LO, LC, NO, NC, CSO or CSC if written beside this valve, else ""."""
VALVE_SCHEMA = obj(cells=arr(cell={"type": "integer"}, shape=STR, is_valve={"type": "boolean"}, valve_type={"type": "string", "enum": VALVE_TYPES}, size=STR, lock=STR))

LABEL_READ_SYSTEM = """You transcribe labels from engineering drawings. You get numbered strips, each cut around one label.
For every strip number copy the main label exactly, character by character, including quotes, slashes and dashes. Lines or symbols may cross the text: read through them.
Ignore fragments of other text at the edges. Put "?" for a character that cannot be read. Never correct a label to what would be usual."""
LABEL_READ_SCHEMA = obj(cells=arr(cell={"type": "integer"}, text=STR))

U = {"type": "boolean"}
# Two requests per tile: one format holding every list is too large for the API to enforce.
SYMBOL_SCHEMA = obj(
    instruments=arr(tag=STR, box=BOX, unsure=U),
    valves=arr(tag=STR, valve_type={"type": "string", "enum": VALVE_TYPES},
               size=STR, lock=STR, fail_position=STR, line_number=STR, box=BOX, text_ids=IDS, unsure=U),
    specials=arr(item=STR, size=STR, text_ids=IDS, box=BOX, unsure=U))
LABEL_SCHEMA = obj(
    lines=arr(number=STR, size=STR, service_code=STR, unit=STR, sequence=STR, spec=STR, insulation=STR, text_ids=IDS, box=BOX, unsure=U),
    equipment=arr(tag=STR, name=STR, type=STR, details=STR, text_ids=IDS, box=BOX, unsure=U),
    nozzles=arr(mark=STR, equipment=STR, size=STR, service=STR, source={"type": "string", "enum": ["drawing", "table"]}, text_ids=IDS, box=BOX, unsure=U),
    connectors=arr(text=STR, drawing_ref=STR, direction={"type": "string", "enum": ["in", "out", ""]}, text_ids=IDS, box=BOX))
PARTS = {"symbols": (SYMBOL_SYSTEM, SYMBOL_SCHEMA), "labels": (LABEL_SYSTEM, LABEL_SCHEMA)}
TILE_KEYS = [*SYMBOL_SCHEMA["properties"], *LABEL_SCHEMA["properties"]]

SHEET_SYSTEM = """You are a process engineer completing lists taken off a P&ID. You get the whole sheet and the ROWS already extracted, each each with its pixel position.
Follow the drawn lines on the image. A black dot is a junction; lines that cross without a dot are not connected. Arrowheads give the flow direction: "from" is upstream, "to" is downstream. Use "" when a connection cannot be followed with confidence; an engineer will rely on this.
sheet: details from the title block.
lines: one entry for each number under LINES. Copy the number exactly. route: first follow the pipe in a few words, from its label upstream and then downstream, naming what it passes and where it ends. Then from_ and to: where it starts and ends (equipment and nozzle, another line number, a tagged valve, or an off-page connector) and the fluid in plain words. A branch ends at the line it joins, not at a line whose label is merely near. Relief, blowdown and vent lines flow towards the flare or vent.
loops: for each key under LOOPS, a short service description (for example "Separator gas outlet pressure") and what the measuring element is connected to (nozzle, line or equipment)."""

SHEET_SCHEMA = obj(sheet=obj(title=STR, drawing_number=STR, revision=STR, plant=STR, status=STR),
                   lines=arr(number=STR, route=STR, from_=STR, to=STR, fluid=STR),
                   loops=arr(key=STR, service=STR, connected_to=STR))


# ---------------------------------------------------------------- local stage
def local(path, index, progress):
    progress("Finding symbols", .02)
    symbols = detect.find_symbols(path, index)
    progress("Reading text", .05)
    texts, source = text.read_page(path, index, lambda f: progress("Reading text", .05 + .2 * f))
    bubbles = detect.bubbles(symbols, texts)
    ids = {(b["cx"], b["cy"]) for b in bubbles}
    return {"bubbles": bubbles, "texts": texts, "text_source": source, "plain_circles": detect.plain_circles(path, index, symbols, ids)}


def tiles(path, index, bubbles):
    """Tile size follows the bubble size, so tags are equally legible on A1 and A3 sheets."""
    W, H = render.page_size(path, index)
    r = float(np.median([b["r"] for b in bubbles])) if bubbles else max(W, H) * .008
    scale = min(max(46 / r, 1.0), 12)
    tw, th = (2240, 1650) if W >= H else (1650, 2240)
    cols = min(4, max(1, int(np.ceil((W * scale - 260) / (tw - 260)))))
    rows = min(4, max(1, int(np.ceil((H * scale - 260) / (th - 260)))))
    ov = 5 * r
    w, h = (W + (cols - 1) * ov) / cols, (H + (rows - 1) * ov) / rows
    out = []
    for j in range(rows):
        for i in range(cols):
            x, y = i * (w - ov), j * (h - ov)
            s = min(tw / w, th / h)
            out.append((x, y, min(W, x + w), min(H, y + h), s))
    return out


def estimate(path, index, loc):
    """Rough cost before running. Constants are typical token counts, deliberately on the high side."""
    from .config import cost, env
    m = env()["model"]
    n, t = len(loc["bubbles"]), tiles(path, index, loc["bubbles"])
    tin = sum(llm.image_tokens(int((a[2] - a[0]) * a[4]), int((a[3] - a[1]) * a[4])) + 3000 for a in t) * 2
    a = cost(m, {"input_tokens": 3500 * (n // 20 + 1), "output_tokens": 45 * n + 400})
    b = cost(m, {"input_tokens": tin, "output_tokens": len(t) * 3500})
    e = cost(m, {"input_tokens": 3200, "output_tokens": 1100}) * ((len(loc["plain_circles"]) + len(labels(loc["texts"]))) / 18 + 2)
    d = 2 * cost(m, {"input_tokens": 12000, "output_tokens": 5000})
    return round(a + b + d + e + .05, 2)


# ---------------------------------------------------------------- Claude passes
def _cell(path, index, b, size, span):
    half = b["r"] * span
    img = render.image(path, index, size / (2 * half), [b["cx"] - half, b["cy"] - half, b["cx"] + half, b["cy"] + half])
    out = np.full((size, size, 3), 255, np.uint8)
    h, w = min(size, img.shape[0]), min(size, img.shape[1])
    out[:h, :w] = img[:h, :w]
    return out


def pass_a(path, index, run, chunk):
    sheet = _contact([(b["id"], _cell(path, index, b, 280, 1.45)) for b in chunk], 280, 5)
    content = [llm.image_block(sheet), {"type": "text", "text": "Cells: " + ", ".join(str(b["id"]) for b in chunk)}]
    res = llm.ask(run, f"crops {chunk[0]['id']}-{chunk[-1]['id']}", CROP_SYSTEM, content, CROP_SCHEMA)
    want = {b["id"] for b in chunk}
    return {c["cell"]: c for c in res["cells"] if c["cell"] in want}


def pass_b(path, index, run, n, tile, texts, part):
    x0, y0, x1, y1, s = tile
    img = render.image(path, index, s, [x0, y0, x1, y1])
    here = []
    for t in texts:
        a = t["bbox"]
        if t.get("in_bubble"):
            continue
        if a[0] >= x0 and a[1] >= y0 and a[2] <= x1 and a[3] <= y1:
            here.append(f'{t["id"]} "{t["text"]}" @{int(((a[0] + a[2]) / 2 - x0) * s)},{int(((a[1] + a[3]) / 2 - y0) * s)}')
    content = [llm.image_block(img), {"type": "text", "text": f"Tile {img.shape[1]}x{img.shape[0]} px.\nTEXT:\n" + "\n".join(here)}]
    res = llm.ask(run, f"tile {n + 1} {part}", PARTS[part][0], content, PARTS[part][1], max_tokens=24000)
    for items in res.values():
        for it in items:
            b = it.get("box") or []
            if len(b) == 4:
                bx = [min(b[0], b[2]), min(b[1], b[3]), max(b[0], b[2]), max(b[1], b[3])]
                it["bbox"] = [min(max(bx[0] / s + x0, x0), x1), min(max(bx[1] / s + y0, y0), y1),
                              min(max(bx[2] / s + x0, x0), x1), min(max(bx[3] / s + y0, y0), y1)]
            else:
                it["bbox"] = None
            it["tile"] = n
    return res


def _contact(cells, size, cols):
    """Numbered cells on one image."""
    head = 34
    rows = -(-len(cells) // cols)
    sheet = np.full((rows * (size + head), cols * size, 3), 255, np.uint8)
    for k, (n, img) in enumerate(cells):
        x, y = (k % cols) * size, (k // cols) * (size + head)
        sheet[y + head:y + head + size, x:x + size] = img
        cv2.rectangle(sheet, (x, y), (x + size - 1, y + head + size - 1), (150, 150, 150), 1)
        cv2.rectangle(sheet, (x, y), (x + size - 1, y + head), (30, 60, 140), -1)
        cv2.putText(sheet, str(n), (x + 8, y + 26), cv2.FONT_HERSHEY_SIMPLEX, .85, (255, 255, 255), 2)
    return sheet


def pass_valves(path, index, run, chunk, r, name="valves"):
    """chunk: [(number, circle)]"""
    cells = [(n, _cell(path, index, c, 280, max(4.4, 1.6 * r / c["r"]))) for n, c in chunk]
    content = [llm.image_block(_contact(cells, 280, 5)), {"type": "text", "text": "Cells: " + ", ".join(str(n) for n, _ in chunk)}]
    res = llm.ask(run, f"{name} {chunk[0][0]}-{chunk[-1][0]}", VALVE_SYSTEM, content, VALVE_SCHEMA)
    want = {n for n, _ in chunk}
    return {c["cell"]: c for c in res["cells"] if c["cell"] in want}


def labels(texts):
    """Strings worth a second, unprompted reading: line numbers and tags outside bubbles."""
    return [t for t in texts if not t.get("in_bubble") and re.search(r"[A-Z0-9\"]+-[A-Z0-9]", t["text"].upper())
            and re.search(r"\d{3,}", t["text"]) and len(t["text"]) <= 40]


def pass_labels(path, index, run, chunk):
    """chunk: [(number, text item)]"""
    H, W = 74, 900
    sheet = np.full((H * len(chunk), W + 70, 3), 255, np.uint8)
    for k, (n, t) in enumerate(chunk):
        x0, y0, x1, y1 = t["bbox"]
        h = (x1 - x0) if t["vertical"] else (y1 - y0)
        a, b = (.35 * h, 1.6 * h) if t["vertical"] else (1.6 * h, .35 * h)
        clip = [x0 - a, y0 - b, x1 + a, y1 + b]
        long = (clip[3] - clip[1]) if t["vertical"] else (clip[2] - clip[0])
        img = render.image(path, index, min((H - 6) / (1.7 * h), (W - 4) / long), clip)
        if t["vertical"]:
            img = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
        img = img[:H - 4, :W]
        sheet[k * H + 2:k * H + 2 + img.shape[0], 70:70 + img.shape[1]] = img
        cv2.rectangle(sheet, (0, k * H), (62, k * H + H - 2), (30, 60, 140), -1)
        cv2.putText(sheet, str(n), (8, k * H + 46), cv2.FONT_HERSHEY_SIMPLEX, .9, (255, 255, 255), 2)
    content = [llm.image_block(sheet), {"type": "text", "text": "Strips: " + ", ".join(str(n) for n, _ in chunk)}]
    res = llm.ask(run, f"labels {chunk[0][0]}-{chunk[-1][0]}", LABEL_READ_SYSTEM, content, LABEL_READ_SCHEMA)
    ids = {n: t["id"] for n, t in chunk}
    return {ids[c["cell"]]: c["text"].strip() for c in res["cells"] if c["cell"] in ids}


def pass_c(path, index, run, b):
    cell = _cell(path, index, b, 760, 1.25)
    res = llm.ask(run, f"zoom {b['id']}", CROP_SYSTEM, [llm.image_block(cell), {"type": "text", "text": f"One cell, number {b['id']}."}],
                  CROP_SCHEMA, effort="medium")
    return res["cells"][0] if res["cells"] else None


def _tag(c):
    if not c:
        return ""
    return isa.normalise(f"{c['letters'].strip()}-{c['number'].strip()}") if c["letters"].strip() and c["number"].strip() else (c["letters"] + c["number"]).strip()


# ---------------------------------------------------------------- merging
def _center(b):
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def _dist(a, b):
    (x, y), (u, v) = _center(a), _center(b)
    return float(np.hypot(x - u, y - v))


def _union(boxes):
    a = np.array(boxes, float)
    return [float(a[:, 0].min()), float(a[:, 1].min()), float(a[:, 2].max()), float(a[:, 3].max())]


def _row(lst, fields, bbox, conf, why, readers=None, loc="geometry"):
    return {"list": lst, "fields": fields, "bbox": [round(float(v), 1) for v in bbox] if bbox else None, "confidence": conf,
            "why": why, "readers": readers or {}, "located_by": loc, "status": "pending", "original": None, "note": ""}


def _dedupe(items, same):
    """Tiles overlap, so the same item can arrive several times; keep one and count the sightings."""
    out = []
    for it in items:
        for o in out:
            if same(o, it):
                o["seen"] += 1
                for k, v in it.items():
                    if isinstance(v, str) and v and not o.get(k):
                        o[k] = v
                o["unsure"] = o.get("unsure", False) and it.get("unsure", False)
                break
        else:
            out.append({**it, "seen": 1})
    return out


def _clean(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def _similar_loose(a, b):
    """The same label with a few misread, missing or extra characters."""
    return difflib.SequenceMatcher(None, _clean(a), _clean(b)).ratio() > .75


def _positions(groups):
    """Which dash-separated part is the size, the spec and so on: the sheet's own majority, applied to every line."""
    votes = {}
    for g in groups:
        parts = g["number"].split("-")
        for k in ("size", "service_code", "unit", "sequence", "spec", "insulation"):
            if g[k] and parts.count(g[k]) == 1:
                votes.setdefault((len(parts), k), []).append(parts.index(g[k]))
    out = {}
    for (n, k), v in votes.items():
        i = max(set(v), key=v.count)
        if v.count(i) >= 3 and v.count(i) > .6 * len(v):
            out.setdefault(n, {})[k] = i
    return out


def _similar(a, b):
    """Same label allowing one misread character."""
    a, b = _clean(a), _clean(b)
    return bool(a) and len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= (1 if len(a) > 5 else 0)


def merge(loc, A, B, C, r, V=None, R=None):
    """A, C: bubble readings by id. B: tile answers. V: valve-circle readings by index. R: label readings by text id."""
    V, R = V or {}, R or {}
    rows = []
    T = {t["id"]: t for t in loc["texts"]}
    allb = {k: [it for res in B for it in res.get(k, []) if it["bbox"]] for k in TILE_KEYS}

    # ---- instrument bubbles: geometry gives the place, three readers vote on the tag
    used = set()
    for b in loc["bubbles"]:
        a = A.get(b["id"])
        seen = [(i, it) for i, it in enumerate(allb["instruments"]) if _dist(it["bbox"], b["bbox"]) < .9 * b["r"]]
        used |= {i for i, _ in seen}
        tile_tags = [isa.normalise(it["tag"]) for _, it in seen if it["tag"]]
        readers = {"ocr": isa.normalise(b["ocr_tag"]) if b["ocr_tag"] else "", "crop": _tag(a),
                   "tile": max(set(tile_tags), key=tile_tags.count) if tile_tags else "", "zoom": _tag(C.get(b["id"]))}
        if a and not a["is_instrument"] and not readers["tile"]:
            continue
        votes = [v for v in readers.values() if v and "?" not in v and all(isa.split(v)[:2])]
        best = max(votes, key=lambda v: (votes.count(v), v == readers["zoom"], v == readers["crop"])) if votes else ""
        n = votes.count(best)
        against = [v for v in votes if v != best]
        if n >= 2 and not against:
            conf, why = "high", f"{n} independent readings agree"
        elif n >= 2:
            conf, why = "medium", f"{n} readings agree, another read {', '.join(sorted(set(against)))}"
        elif votes and not against:
            conf, why = "low", "Only one reader could read this tag"
        elif votes:
            conf, why = "low", "Readers disagree: " + ", ".join(f"{k} {v}" for k, v in readers.items() if v)
        else:
            best = next((v for v in (readers["zoom"], readers["crop"], readers["tile"]) if v), "")
            conf, why = "low", f"Only part of the tag could be read: {best}" if best else "Symbol found but its tag could not be read"
        rows.append(_row("instruments", _inst_fields(best, detect.symbol_meaning(b)), b["bbox"], conf, why, readers))

    extra = _dedupe([it for i, it in enumerate(allb["instruments"]) if i not in used and it["tag"]],
                    lambda o, i: _similar(o["tag"], i["tag"]) and _dist(o["bbox"], i["bbox"]) < 2.5 * r)
    extra.sort(key=lambda it: -len(it["tag"]))  # one symbol read twice: keep the fuller tag
    extra = _dedupe(extra, lambda o, i: _dist(o["bbox"], i["bbox"]) < .5 * r)
    for it in extra:
        tag = isa.normalise(it["tag"])
        # An actuated valve reported as a bubble belongs to the valve list.
        if any(isa.normalise(v["tag"]) == tag for v in allb["valves"] if v["tag"]):
            continue
        rows.append(_row("instruments", _inst_fields(tag, ""), it["bbox"], "low", "Found only by the tile pass; no outline was detected here",
                         {"tile": tag}, "model"))

    def place(it, prefer_text):
        """Exact text box when the item cites one; otherwise the model's box, marked approximate."""
        near = [T[t]["bbox"] for t in it.get("text_ids", []) if t in T and _dist(T[t]["bbox"], it["bbox"]) < 9 * r]
        if prefer_text and near:
            return _union(near), "text"
        return it["bbox"], "model"

    def label(it, near):
        """Unprompted crop reading of the label an item cites, or of a label that says nearly the same thing."""
        ids = [t for t in it.get("text_ids", []) if t in R and _similar_loose(R[t], near)]
        return R[ids[0]] if ids else next((v for v in R.values() if _clean(v) == _clean(near)), "")

    ocr_text = {_clean(t["text"]) for t in loc["texts"]}

    # ---- valves: circles come from geometry with their own reading; tiles add tags and every other symbol
    circles = loc["plain_circles"]
    slots = {i: {"crop": V[i], "tiles": []} for i in V if V[i]["is_valve"]}
    other = []
    marks_seen = {_clean(z["mark"]) for z in allb["nozzles"]}
    for v in allb["valves"]:
        if _clean(v["tag"]) in marks_seen or not re.search(r"\d", v["tag"]):
            v["tag"] = ""  # a nozzle mark, or a size such as TBA, written beside the valve
        cx, cy = _center(v["bbox"])
        near = [(np.hypot(p["cx"] - cx, p["cy"] - cy), i) for i, p in enumerate(circles) if i in slots or i not in V]
        d, i = min(near, default=(1e9, -1))
        if d < .8 * r and v["valve_type"] in ("ball", "gate", "globe", "butterfly", "needle", "plug", "other"):
            slots.setdefault(i, {"crop": None, "tiles": []})["tiles"].append(v)
        else:
            other.append(v)

    def valve_row(tag, kind, size, line, lock, fail, bbox, conf, why, readers, how):
        letters, num, _ = isa.split(tag)
        lock = lock.strip().upper()
        lock = lock if lock in ("LO", "LC", "NO", "NC", "CSO", "CSC") else ""  # a size such as TBA can land here
        return _row("valves", {"tag": tag, "type": kind, "size": size, "line": line, "lock": lock, "fail": fail,
                               "function": isa.describe(letters), "loop": num, "service": "", "set_pressure": ""}, bbox, conf, why, readers, how)

    def same_valve(o, i):
        if o["tag"] and i["tag"]:
            return isa.normalise(o["tag"]) == isa.normalise(i["tag"]) and _dist(o["bbox"], i["bbox"]) < 6 * r
        return _dist(o["bbox"], i["bbox"]) < .9 * r
    for v in _dedupe(sorted(other, key=lambda v: not v["tag"]), same_valve):
        tag = isa.normalise(v["tag"]) if v["tag"] else ""
        seen = isa.normalise(label(v, v["tag"])) if tag else ""
        if tag and seen and seen == tag:
            conf, why = "high", "Tag read the same way again from its own crop"
        elif tag and seen:
            conf, why, tag = "medium", f"Tile read {tag}, crop read {seen}", seen
        else:
            conf, why = "low" if v["unsure"] else "medium", "The model was unsure about this valve" if v["unsure"] else "Read by the tile pass only"
        row = valve_row(tag, v["valve_type"], v["size"], v["line_number"], v["lock"], v["fail_position"], v["bbox"], conf, why, {}, "model")
        if v["valve_type"] == "relief":
            hit = [t for t in loc["texts"] if re.search(r"\bSET\b", t["text"].upper()) and _dist(t["bbox"], v["bbox"]) < 7 * r]
            if hit:
                txt = min(hit, key=lambda t: _dist(t["bbox"], v["bbox"]))["text"]
                m = re.match(r"(.*?(?:bar|psi|kpa|mpa)\s?\(?[ga]?\)?)", txt, re.I)
                row["fields"]["set_pressure"] = (m.group(1) if m else txt).strip()
        rows.append(row)
    def usual(i):
        """What the crops call this outline elsewhere on the sheet, when nearly all of them agree."""
        kinds = [V[j]["valve_type"] for j in slots if j != i and j in V and abs(circles[j]["r"] / circles[i]["r"] - 1) < .1]
        top = max(set(kinds), key=kinds.count, default="")
        return top if kinds.count(top) >= 5 and kinds.count(top) > .75 * len(kinds) else ""

    for i in sorted(slots):
        c, ts, p = slots[i]["crop"], slots[i]["tiles"], circles[i]
        if c and not ts and c["valve_type"] not in ("ball", "globe", "butterfly", "plug", "other"):
            continue  # not a round valve: the crop is describing the symbol next to this circle, e.g. a relief valve beside its pilot
        first = lambda k: next((t[k] for t in ts if t[k]), "")
        tag = isa.normalise(first("tag")) if first("tag") else ""  # e.g. a ball valve with an HV tag
        kind, size, lock = (c["valve_type"], c["size"] or first("size"), c["lock"]) if c else (first("valve_type"), first("size"), first("lock"))
        diff = []
        if c and ts:
            diff = [f"{n}: crop {c[a] or 'none'}, tile {first(b) or 'none'}" for n, a, b in (("type", "valve_type", "valve_type"), ("size", "size", "size"), ("lock", "lock", "lock"))
                    if _clean(c[a]) not in {_clean(t[b]) for t in ts}]
        if c and ts and not diff:
            conf, why = "high", "Outline found by geometry; crop and tile readings agree"
        elif diff:
            conf, why = "medium", "Crop and tile differ on " + "; ".join(diff)
        else:
            conf, why = "medium", "Outline found by geometry, read once"
            if c and kind != "globe" and usual(i) not in ("", kind):
                why = f"Read once, as {kind}; the same outline reads {usual(i)} elsewhere on this sheet"
                kind = usual(i)
        q = p["r"] * 1.5
        rows.append(valve_row(tag, kind, size, first("line_number"), lock or first("lock"), first("fail_position"),
                              [p["cx"] - q, p["cy"] - q, p["cx"] + q, p["cy"] + q], conf, why, {}, "geometry"))

    # ---- lines: one row per number, with every label position kept
    groups = []
    for it in allb["lines"]:
        if not it["number"]:
            continue
        box, how = place(it, True)
        seen = label(it, it["number"])
        if "?" in seen:
            seen = ""
        g = next((g for g in groups if _clean(g["number"]) == _clean(seen or it["number"])), None)
        if not g:
            g = {**it, "number": seen or it["number"], "places": [], "how": how, "pairs": []}
            groups.append(g)
        g["pairs"].append((it["number"], seen))
        if not any(_dist(box, p) < 2 * r for p in g["places"]):
            g["places"].append(box)
    index = _positions(groups)
    for g in groups:
        parts = g["number"].split("-")
        for k, i in index.get(len(parts), {}).items():
            g[k] = parts[i]
        agree = [n for n, seen in g["pairs"] if seen and _clean(n) == _clean(seen)]
        wrong = sorted({n for n, seen in g["pairs"] if seen and _clean(n) != _clean(seen)})
        size = g["size"].strip()
        if size and not SIZE.match(size):
            conf, why = "low", f'"{size}" is not a pipe size, so the label is probably partly hidden on the drawing'
        elif agree and not wrong:
            conf, why = "high", "Read the same way again from its own crop"
        elif wrong:
            conf, why = "medium", f"Also read as {', '.join(wrong)}"
        else:
            conf, why = "medium", "Read by the tile pass only"
        row = _row("lines", {"number": g["number"], "size": g["size"], "service_code": g["service_code"], "unit": g["unit"],
                             "sequence": g["sequence"], "spec": g["spec"], "insulation": g["insulation"], "from": "", "to": "", "fluid": ""},
                   g["places"][0], conf, why, {}, g["how"])
        row["places"] = [[round(float(v), 1) for v in p] for p in g["places"]]
        rows.append(row)

    # ---- equipment
    taken = {_clean(x["fields"].get("tag", "")) for x in rows}
    for e in _dedupe([x for x in allb["equipment"] if x["tag"] and _clean(x["tag"]) not in taken], lambda o, i: _clean(o["tag"]) == _clean(i["tag"])):
        hits = [t for t in loc["texts"] if _clean(e["tag"]) and _clean(t["text"]) == _clean(e["tag"])]
        box, how = ((max(hits, key=lambda t: t["bbox"][3] - t["bbox"][1])["bbox"], "text") if hits else place(e, True))
        rows.append(_row("equipment", {k: e[k] for k in ("tag", "name", "type", "details")}, box,
                         "high" if hits else "medium", "Tag also read by OCR" if hits else "Read by the tile pass only", {"tile": e["tag"]}, how))

    # ---- nozzles: a table row and a mark on the drawing are the same nozzle
    marks = {}
    for z in allb["nozzles"]:
        if z["mark"]:
            box, how = place(z, True)
            marks.setdefault(re.sub(r"\s", "", z["mark"].upper()), []).append({**z, "bbox": box, "how": how})
    # A table row such as N6A/B stands for N6A and N6B when the drawing marks them one by one.
    for mark in [m for m in marks if re.fullmatch(r"[A-Z]+\d+[A-Z](?:/[A-Z])+", m)]:
        stem = re.match(r"[A-Z]+\d+", mark).group()
        each = [stem + c for c in mark[len(stem):].split("/")]
        if all(e in marks for e in each) and not any(z["source"] == "drawing" for z in marks[mark]):
            for e in each:
                marks[e] += marks[mark]
            del marks[mark]
    # VB (vortex breaker) and the like: a mark with no number where the sheet's nozzle marks have numbers.
    if sum(bool(re.search(r"\d", m)) for m in marks) >= 5:
        marks = {m: z for m, z in marks.items() if re.search(r"\d", m) or any(q["source"] == "table" for q in z)}
    for mark, zs in marks.items():
        table = [z for z in zs if z["source"] == "table"]
        drawn = [z for z in zs if z["source"] == "drawing"]
        first = (drawn or table)[0]
        val = lambda k: next((z[k] for z in table + drawn if z[k]), "")
        rows.append(_row("nozzles", {"mark": mark, "equipment": val("equipment"), "size": val("size"), "service": val("service"),
                                     "on_drawing": "yes" if drawn else "no", "in_table": "yes" if table else "no"}, first["bbox"],
                         "high" if table and drawn else "medium",
                         "On the drawing and in the table" if table and drawn else "Only in the table" if table else "Only on the drawing",
                         {"tile": mark}, first["how"]))

    # ---- off-page connectors and specials
    for c in _dedupe(allb["connectors"], lambda o, i: _dist(o["bbox"], i["bbox"]) < 4 * r):
        rows.append(_row("connectors", {k: c[k] for k in ("text", "drawing_ref", "direction")}, c["bbox"], "medium", "Read by the tile pass", {}, "model"))
    on_valve = lambda p: any(np.hypot(circles[i]["cx"] - _center(p["bbox"])[0], circles[i]["cy"] - _center(p["bbox"])[1]) < .5 * r for i in slots)
    for p in _dedupe([p for p in allb["specials"] if not on_valve(p)], lambda o, i: _dist(o["bbox"], i["bbox"]) < .8 * r):
        rows.append(_row("specials", {k: p[k] for k in ("item", "size")}, p["bbox"], "low" if p["unsure"] else "medium", "Read by the tile pass only", {}, "model"))
    return rows


def _inst_fields(tag, symbol):
    letters, num, suffix = isa.split(tag)
    return {"tag": tag, "function": isa.describe(letters), "variable": isa.variable(letters), "loop": num, "location": symbol,
            "service": "", "connected_to": "", "setpoint": ""}


# ---------------------------------------------------------------- the run
def analyse(path, index, loc, run, progress):
    """Returns (rows, sheet, warnings). Falls back to local reading when Claude is unavailable."""
    warnings, A, B, C, V, R = [], {}, [], {}, {}, {}
    bubbles, T = loc["bubbles"], tiles(path, index, loc["bubbles"])
    r = float(np.median([b["r"] for b in bubbles])) if bubbles else max(render.page_size(path, index)) * .008
    chunks = [bubbles[i:i + 20] for i in range(0, len(bubbles), 20)]
    inside = lambda t: any(abs((t["bbox"][0] + t["bbox"][2]) / 2 - b["cx"]) < b["r"] and abs((t["bbox"][1] + t["bbox"][3]) / 2 - b["cy"]) < b["r"] for b in bubbles)
    for t in loc["texts"]:
        t["in_bubble"] = inside(t)
    split = lambda xs, n: [xs[i:i + n] for i in range(0, len(xs), n)]
    circles = split(list(enumerate(loc["plain_circles"][:200], 1)), 20)
    strips = split(list(enumerate(labels(loc["texts"])[:200], 1)), 16)
    progress("Claude is reading the drawing", .28)
    with ThreadPoolExecutor(8) as ex:
        jobs = {ex.submit(pass_a, path, index, run, c): ("a", f"crop sheet {i + 1}") for i, c in enumerate(chunks)}
        jobs |= {ex.submit(pass_b, path, index, run, i, t, loc["texts"], part): ("b", f"Tile {i + 1} {part}") for i, t in enumerate(T) for part in PARTS}
        jobs |= {ex.submit(pass_valves, path, index, run, c, r): ("v", f"Valve sheet {i + 1}") for i, c in enumerate(circles)}
        jobs |= {ex.submit(pass_labels, path, index, run, c): ("r", f"Label sheet {i + 1}") for i, c in enumerate(strips)}
        for n, f in enumerate(as_completed(jobs)):
            kind, name = jobs[f]
            try:
                if kind == "b":
                    B.append(f.result())
                else:
                    {"a": A, "v": V, "r": R}[kind].update(f.result())
            except llm.LLMError as e:
                warnings.append(f"{name} was not read: {e}")
            progress(f"Claude is reading the drawing ({n + 1} of {len(jobs)})", .28 + .5 * (n + 1) / len(jobs))
    V = {n - 1: c for n, c in V.items()}
    for i, c in V.items():
        loc["plain_circles"][i]["valve"] = c["is_valve"]
    B.sort(key=lambda res: next((it["tile"] for v in res.values() for it in v), 0))

    rows = merge(loc, A, B, C, r, V, R)
    doubt = [b for b in bubbles if any(x["bbox"] == [round(v, 1) for v in b["bbox"]] and x["confidence"] != "high" for x in rows)]
    if A and doubt:
        progress(f"Re-reading {len(doubt)} uncertain tags", .8)
        with ThreadPoolExecutor(6) as ex:
            jobs = {ex.submit(pass_c, path, index, run, b): b["id"] for b in doubt[:40]}
            for f in as_completed(jobs):
                try:
                    C[jobs[f]] = f.result()
                except llm.LLMError as e:
                    warnings.append(f"Re-read of symbol {jobs[f]} failed: {e}")
        rows = merge(loc, A, B, C, r, V, R)
    for i, row in enumerate(rows):
        row["id"] = f"{row['list'][0]}{i + 1}"

    sheet = {}
    if B:
        progress("Following lines and loops", .88)
        with ThreadPoolExecutor(3) as ex:
            again = ex.submit(pass_d, path, index, run, rows, True)
            lines, types = ex.submit(pass_d, path, index, run, rows), ex.submit(pass_types, path, index, run, rows, r)
        try:
            one = lines.result()
            sheet = one["sheet"]
        except llm.LLMError as e:
            one = None
            warnings.append(f"Services were not filled in: {e}")
        try:
            two = again.result()
        except llm.LLMError as e:
            two = None
            warnings.append(f"Line ends were not read a second time: {e}")
        fill_ends(rows, one, two)
        try:
            types.result()
        except llm.LLMError as e:
            warnings.append(f"Valve types were not read a second time: {e}")
    fill_sizes(rows, loc["texts"], r)
    link_interlocks(rows, r)
    return rows, sheet, warnings


SIZE = re.compile(r"^(?:DN\s?)?\d[\d./ -]*(?:\"|''|IN|MM|NB)?$|^(?:TBA|TBC|TBD|HOLD|LATER)$", re.I)


def _loop(x):
    """P-101 and SDV-101 share a number but do different jobs, so a loop is keyed by variable and number."""
    f = x["fields"]
    a = isa.split(f.get("tag", ""))[0]
    if x["list"] not in ("instruments", "valves") or not a:
        return ""
    safety = a[0] in "ZXI" or a in isa.SPECIAL and isa.variable(a) == "Safety / on-off"
    return f"{'SAFETY' if safety else a[0]}-{f['loop']}"


def _gap(a, b):
    return float(np.hypot(max(a[0] - b[2], b[0] - a[2], 0), max(a[1] - b[3], b[1] - a[3], 0)))


def fill_sizes(rows, texts, r):
    """A blank size with a size printed right against the valve: take the printed one, unless a neighbour of that size owns it."""
    valves = [x for x in rows if x["list"] == "valves"]
    sizes = [t for t in texts if not t.get("in_bubble") and SIZE.match(t["text"].strip()) and re.search(r'"|^TB', t["text"].strip().upper())]
    for x in valves:
        hit = [] if x["fields"]["size"] else [t for t in sizes if _gap(x["bbox"], t["bbox"]) < .2 * r]
        hit = [t for t in hit if not any(v is not x and _clean(v["fields"]["size"]) == _clean(t["text"]) and _gap(v["bbox"], t["bbox"]) < r for v in valves)]
        if len(hit) == 1:
            x["fields"]["size"] = hit[0]["text"].strip()
            x["why"] += ". Size taken from the text beside it, not read by Claude"
            x["confidence"] = "low" if x["confidence"] == "low" else "medium"


ACTUATED = ("control", "shutdown", "blowdown", "relief")


def pass_types(path, index, run, rows, r):
    """Second reading of the type of every valve that only the tile pass has seen. The actuator already defines the others."""
    todo = [x for x in rows if x["list"] == "valves" and x["located_by"] == "model" and x["fields"]["type"] not in ACTUATED][:200]
    cells = []
    for n, x in enumerate(todo, 1):
        cx, cy = _center(x["bbox"])
        b = x["bbox"]
        cells.append((n, {"cx": cx, "cy": cy, "r": max(b[2] - b[0], b[3] - b[1]) / 2}))
    seen = {}
    with ThreadPoolExecutor(6) as ex:
        for got in ex.map(lambda c: pass_valves(path, index, run, c, r, "types"), [cells[i:i + 20] for i in range(0, len(cells), 20)]):
            seen.update(got)
    for n, x in enumerate(todo, 1):
        c, f = seen.get(n), x["fields"]
        if not c:
            continue
        if not c["is_valve"]:
            x["confidence"], x["why"] = "low", f"The close-up does not look like a valve: {c['shape']}"
        elif c["valve_type"] == f["type"]:
            x["why"] += "; type confirmed by the close-up"
            if not f["tag"] and x["confidence"] == "medium":
                x["confidence"] = "high"
        else:
            x["why"] = f"Type unsure: the tile read {f['type']}, the close-up shows {c['shape']}. " + x["why"]
            f["type"] = c["valve_type"]
            x["confidence"] = "low" if x["confidence"] == "low" else "medium"


def link_interlocks(rows, r):
    """An interlock diamond drawn beside an on/off valve acts on that valve. Position only: the sheet draws no link that can be followed."""
    acts = [x for x in rows if x["list"] == "valves" and x["fields"]["tag"] and x["fields"]["type"] in ("shutdown", "blowdown")]
    for x in rows:
        if x["list"] == "instruments" and x["fields"]["location"] == "Interlock logic" and acts:
            v = min(acts, key=lambda v: _dist(v["bbox"], x["bbox"]))
            near = _dist(v["bbox"], x["bbox"]) < 7 * r
            x["fields"]["connected_to"] = f"Drawn beside {v['fields']['tag']} (by position, confirm it acts on this valve)" if near else ""


def _same_end(a, b):
    a, b = (re.sub(r"\b(FROM|TO)\b", "", v.upper()) for v in (a, b))
    a, b = _clean(a), _clean(b)
    return a == b or bool(a and b) and (a in b or b in a)


def fill_ends(rows, one, two):
    """Line ends count only when two separate readings agree. Matched by the printed number, never by position in a list."""
    first, again = ({_clean(q["number"]): q for q in (res or {}).get("lines", [])} for res in (one, two))
    for x in rows:
        if x["list"] != "lines":
            continue
        k = _clean(x["fields"]["number"])
        a, b = first.get(k), again.get(k)
        if not a and not b:
            continue
        q = a or b
        x["fields"].update({"from": q["from_"], "to": q["to"], "fluid": q["fluid"]})
        doubt = [f"{n} {(a[f] or 'blank')} or {(b[f] or 'blank')}" for n, f in (("starts at", "from_"), ("ends at", "to")) if not _same_end(a[f], b[f])] if a and b else ["start and end were read only once"]
        if doubt:
            x["why"] += ". Check the ends: " + "; ".join(doubt)
            x["confidence"] = "low" if x["confidence"] == "low" else "medium"


def pass_d(path, index, run, rows, second=False):
    W, H = render.page_size(path, index)
    s = min(2540 / max(W, H), (4700 * 784 / (W * H)) ** .5)
    listing, pipes = [], []
    for x in rows:
        if x["list"] in ("instruments", "valves", "lines", "equipment", "nozzles", "connectors") and x["bbox"]:
            f = x["fields"]
            name = f.get("tag") or f.get("number") or f.get("mark") or f.get("text") or f"({f.get('type', '')} valve)"
            cx, cy = _center(x["bbox"])
            if x["list"] == "lines" and x["confidence"] == "low":
                name += " (label partly hidden on the drawing)"
            at = " and ".join(f"@{int(_center(b)[0] * s)},{int(_center(b)[1] * s)}" for b in (x.get("places") or [x["bbox"]])[:4])
            (pipes if x["list"] == "lines" else listing).append(f"{x['list'][:-1] if x['list'] != 'lines' else ''} {name} {at}".strip())
    loops = {}
    for x in rows:
        if _loop(x):
            loops.setdefault(_loop(x), []).append(x["fields"]["tag"])
    if second:
        pipes.reverse()
    listing += ["LINES:"] + pipes + ["LOOPS:"] + [f"{k}: {', '.join(sorted(set(v)))}" for k, v in loops.items()]
    res = llm.ask(run, "sheet again" if second else "sheet", SHEET_SYSTEM, [llm.image_block(render.image(path, index, s)), {"type": "text", "text": "ROWS:\n" + "\n".join(listing)}],
                  SHEET_SCHEMA, max_tokens=24000, effort="medium")
    if second:
        return res
    known = {_clean(q["key"]): q for q in res["loops"]}
    for x in rows:
        q = known.get(_clean(_loop(x)))
        if q and x["list"] in ("instruments", "valves"):
            x["fields"]["service"] = q["service"]
            if x["list"] == "instruments":
                x["fields"]["connected_to"] = q["connected_to"]
    return res
