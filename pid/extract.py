"""The reading pipeline.

  local     outlines (geometry) + text (PDF layer or OCR)
  pass A    numbered crops of each outline -> tag.     Location is already known.
  pass B    overlapping tiles -> everything else, plus a second, independent reading of the bubbles
  merge     three readers (OCR, A, B) vote; confidence is their agreement, not a model's self-rating
  pass C    only the disagreements are re-read alone at high zoom, without seeing earlier answers
  pass D    whole sheet + extracted rows -> service, from/to, sheet details
"""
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

TILE_SYSTEM = """You are a process engineer taking lists off a piping and instrumentation diagram (P&ID).
You get one tile of a larger sheet, and TEXT: strings found on this tile with ids and pixel positions. TEXT comes from OCR and can be wrong or missing; trust the image over it.
Report only what is visible on this tile. Do not infer items that should exist. Leave a field "" when the drawing does not show it. Copy TBA, TBC and HOLD exactly as drawn.
Skip an item if the tile edge cuts through its symbol; the neighbouring tile overlaps and will have it.

instruments: every bubble (circle, circle in square, diamond, diamond in square, hexagon). tag = LETTERS-NUMBER, for example the letters XX over 123 give XX-123.
valves: every valve symbol, tagged or not, including small drain, vent and instrument isolation valves. Two triangles meeting = gate or globe family; with a filled ball in the middle = globe; a circle between two bars or in a bow-tie = ball; a Z or N shape or flap = check; angled body with a spring = relief. dome actuator = control valve; box or piston actuator = on/off shutdown or blowdown.
  Empty circles sitting between bars on a pipe are ball valves, not instruments.
  lock: LO, LC, NO, NC, CSO or CSC when written beside the valve. fail_position: FC, FO or FL when written. size: as written beside it. line_number: only if the line's number is evident on this tile.
lines: every pipe line number label, copied in full, once for each label. Split it into size, service_code, unit, sequence, spec, insulation where the parts are clear.
equipment: vessels, pumps, exchangers, compressors, tanks, filters, with a tag. Also include one for each equipment data table; put table values in details as "NAME: value; NAME: value".
nozzles: nozzle and manway marks on equipment (source "drawing"), and each row of a nozzle table (source "table").
connectors: off-page connector arrows. text = destination or origin, drawing_ref = drawing number inside the arrow or "".
specials: reducers, spectacle blinds, spacers, orifice plates, strainers, blind flanges, spec breaks, vents, vortex breakers. No valves.
unsure = true whenever the text or symbol type is not clear."""

U = {"type": "boolean"}
TILE_SCHEMA = obj(
    instruments=arr(tag=STR, box=BOX, unsure=U),
    valves=arr(tag=STR, valve_type={"type": "string", "enum": ["ball", "gate", "globe", "check", "butterfly", "needle", "plug", "control", "shutdown", "blowdown", "relief", "other"]},
               size=STR, lock=STR, fail_position=STR, line_number=STR, box=BOX, text_ids=IDS, unsure=U),
    lines=arr(number=STR, size=STR, service_code=STR, unit=STR, sequence=STR, spec=STR, insulation=STR, text_ids=IDS, box=BOX, unsure=U),
    equipment=arr(tag=STR, name=STR, type=STR, details=STR, text_ids=IDS, box=BOX, unsure=U),
    nozzles=arr(mark=STR, equipment=STR, size=STR, service=STR, source={"type": "string", "enum": ["drawing", "table"]}, text_ids=IDS, box=BOX, unsure=U),
    connectors=arr(text=STR, drawing_ref=STR, direction={"type": "string", "enum": ["in", "out", ""]}, text_ids=IDS, box=BOX),
    specials=arr(item=STR, size=STR, text_ids=IDS, box=BOX, unsure=U))

SHEET_SYSTEM = """You are a process engineer completing lists taken off a P&ID. You get the whole sheet and the ROWS already extracted, each with its id and pixel position.
Follow the drawn lines on the image. Use "" when a connection cannot be followed with confidence; an engineer will rely on this.
sheet: details from the title block.
lines: for each line id, where it starts and ends (equipment and nozzle, another line number, or an off-page connector) and the fluid in plain words.
loops: for each loop number, a short service description (for example "Separator gas outlet pressure") and what the measuring element is connected to (nozzle, line or equipment)."""

SHEET_SCHEMA = obj(sheet=obj(title=STR, drawing_number=STR, revision=STR, plant=STR, status=STR),
                   lines=arr(id=STR, from_=STR, to=STR, fluid=STR),
                   loops=arr(number=STR, service=STR, connected_to=STR))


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
    tin = sum(llm.image_tokens(int((a[2] - a[0]) * a[4]), int((a[3] - a[1]) * a[4])) + 3500 for a in t)
    a = cost(m, {"input_tokens": 3500 * (n // 20 + 1), "output_tokens": 45 * n + 400})
    b = cost(m, {"input_tokens": tin, "output_tokens": len(t) * 5000})
    d = cost(m, {"input_tokens": 14000, "output_tokens": 7000})
    return round(a + b + d + .05, 2)


# ---------------------------------------------------------------- Claude passes
def _cell(path, index, b, size, span):
    half = b["r"] * span
    img = render.image(path, index, size / (2 * half), [b["cx"] - half, b["cy"] - half, b["cx"] + half, b["cy"] + half])
    out = np.full((size, size, 3), 255, np.uint8)
    h, w = min(size, img.shape[0]), min(size, img.shape[1])
    out[:h, :w] = img[:h, :w]
    return out


def pass_a(path, index, run, chunk):
    size, cols, head = 280, 5, 34
    rows = -(-len(chunk) // cols)
    sheet = np.full((rows * (size + head), cols * size, 3), 255, np.uint8)
    for k, b in enumerate(chunk):
        x, y = (k % cols) * size, (k // cols) * (size + head)
        sheet[y + head:y + head + size, x:x + size] = _cell(path, index, b, size, 1.45)
        cv2.rectangle(sheet, (x, y), (x + size - 1, y + head + size - 1), (150, 150, 150), 1)
        cv2.rectangle(sheet, (x, y), (x + size - 1, y + head), (30, 60, 140), -1)
        cv2.putText(sheet, str(b["id"]), (x + 8, y + 26), cv2.FONT_HERSHEY_SIMPLEX, .85, (255, 255, 255), 2)
    content = [llm.image_block(sheet), {"type": "text", "text": "Cells: " + ", ".join(str(b["id"]) for b in chunk)}]
    res = llm.ask(run, f"crops {chunk[0]['id']}-{chunk[-1]['id']}", CROP_SYSTEM, content, CROP_SCHEMA)
    want = {b["id"] for b in chunk}
    return {c["cell"]: c for c in res["cells"] if c["cell"] in want}


def pass_b(path, index, run, n, tile, texts):
    x0, y0, x1, y1, s = tile
    img = render.image(path, index, s, [x0, y0, x1, y1])
    here = []
    for t in texts:
        a = t["bbox"]
        if a[0] >= x0 and a[1] >= y0 and a[2] <= x1 and a[3] <= y1:
            here.append(f'{t["id"]} "{t["text"]}" @{int(((a[0] + a[2]) / 2 - x0) * s)},{int(((a[1] + a[3]) / 2 - y0) * s)}')
    content = [llm.image_block(img), {"type": "text", "text": f"Tile {img.shape[1]}x{img.shape[0]} px.\nTEXT:\n" + "\n".join(here)}]
    res = llm.ask(run, f"tile {n + 1}", TILE_SYSTEM, content, TILE_SCHEMA, max_tokens=24000)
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


def _similar(a, b):
    """Same label allowing one misread character."""
    a, b = _clean(a), _clean(b)
    return bool(a) and len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= (1 if len(a) > 5 else 0)


def merge(loc, A, B, C, r):
    rows = []
    T = {t["id"]: t for t in loc["texts"]}
    allb = {k: [it for res in B for it in res[k] if it["bbox"]] for k in TILE_SCHEMA["properties"]}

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
        votes = [v for v in readers.values() if v and "?" not in v]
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
            conf, why = "low", "Symbol found but its tag could not be read"
        rows.append(_row("instruments", _inst_fields(best, detect.symbol_meaning(b)), b["bbox"], conf, why, readers))

    extra = _dedupe([it for i, it in enumerate(allb["instruments"]) if i not in used and it["tag"]],
                    lambda o, i: _similar(o["tag"], i["tag"]) and _dist(o["bbox"], i["bbox"]) < 2.5 * r)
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

    # ---- valves
    def same_valve(o, i):
        if o["tag"] and i["tag"]:
            return isa.normalise(o["tag"]) == isa.normalise(i["tag"]) and _dist(o["bbox"], i["bbox"]) < 6 * r
        return _dist(o["bbox"], i["bbox"]) < .55 * r
    vs = []
    for v in allb["valves"]:
        # Snap to an exact outline when a plain circle (ball valve body) sits under the model's box.
        c = [p for p in loc["plain_circles"] if np.hypot(p["cx"] - _center(v["bbox"])[0], p["cy"] - _center(v["bbox"])[1]) < .8 * r]
        if c and v["valve_type"] in ("ball", "other", "butterfly", "needle", "plug", "gate", "globe"):
            p = min(c, key=lambda p: np.hypot(p["cx"] - _center(v["bbox"])[0], p["cy"] - _center(v["bbox"])[1]))
            v = {**v, "bbox": [p["cx"] - p["r"] * 1.5, p["cy"] - p["r"] * 1.5, p["cx"] + p["r"] * 1.5, p["cy"] + p["r"] * 1.5], "exact": True}
        vs.append(v)
    ocr_text = {_clean(t["text"]) for t in loc["texts"]}
    for v in _dedupe(sorted(vs, key=lambda v: (not v["tag"], not v.get("exact"))), same_valve):
        tag = isa.normalise(v["tag"]) if v["tag"] else ""
        letters, num, _ = isa.split(tag)
        in_ocr = bool(tag) and any(_clean(tag) in t for t in ocr_text)
        if v["unsure"]:
            conf, why = "low", "The model was unsure about this valve"
        elif in_ocr or (v.get("exact") and v["seen"] > 1):
            conf, why = "high", "Tag also read by OCR" if in_ocr else "Outline found by geometry and seen in more than one tile"
        else:
            conf, why = "medium", "Outline found by geometry, read once" if v.get("exact") else "Read by the tile pass only"
        f = {"tag": tag, "type": v["valve_type"], "size": v["size"], "line": v["line_number"], "lock": v["lock"],
             "fail": v["fail_position"], "function": isa.describe(letters), "loop": num, "service": "", "set_pressure": ""}
        if v["valve_type"] == "relief":
            hit = [t for t in loc["texts"] if re.search(r"\bSET\b", t["text"].upper()) and _dist(t["bbox"], v["bbox"]) < 7 * r]
            if hit:
                f["set_pressure"] = re.split(r"[A-Z]{2,4}-\d", min(hit, key=lambda t: _dist(t["bbox"], v["bbox"]))["text"])[0].strip()
        rows.append(_row("valves", f, v["bbox"], conf, why, {"tile": tag} if tag else {}, "geometry" if v.get("exact") else "model"))

    # ---- lines: one row per number, with every label position kept
    groups = []
    for it in allb["lines"]:
        if not it["number"]:
            continue
        box, how = place(it, True)
        for g in groups:
            if _clean(g["number"]) == _clean(it["number"]):
                break
        else:
            g = {**it, "places": [], "how": how}
            groups.append(g)
        if not any(_dist(box, p) < 2 * r for p in g["places"]):
            g["places"].append(box)
        g["seen"] = g.get("seen", 0) + 1
    for g in groups:
        ok = any(_clean(g["number"]) in t for t in ocr_text)
        conf, why = ("high", "Number also read by OCR") if ok else ("medium", "OCR read this label differently or not at all")
        row = _row("lines", {"number": g["number"], "size": g["size"], "service_code": g["service_code"], "unit": g["unit"],
                             "sequence": g["sequence"], "spec": g["spec"], "insulation": g["insulation"], "from": "", "to": "", "fluid": ""},
                   g["places"][0], "low" if g["unsure"] and not ok else conf, why, {"tile": g["number"]}, g["how"])
        row["places"] = [[round(float(v), 1) for v in p] for p in g["places"]]
        rows.append(row)

    # ---- equipment
    for e in _dedupe([x for x in allb["equipment"] if x["tag"]], lambda o, i: _clean(o["tag"]) == _clean(i["tag"])):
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
    for p in _dedupe(allb["specials"], lambda o, i: _dist(o["bbox"], i["bbox"]) < .8 * r):
        rows.append(_row("specials", {k: p[k] for k in ("item", "size")}, p["bbox"], "low" if p["unsure"] else "medium", "Read by the tile pass only", {}, "model"))
    return rows


def _inst_fields(tag, symbol):
    letters, num, suffix = isa.split(tag)
    return {"tag": tag, "function": isa.describe(letters), "variable": isa.variable(letters), "loop": num, "location": symbol,
            "service": "", "connected_to": "", "setpoint": ""}


# ---------------------------------------------------------------- the run
def analyse(path, index, loc, run, progress):
    """Returns (rows, sheet, warnings). Falls back to local reading when Claude is unavailable."""
    warnings, A, B, C = [], {}, [], {}
    bubbles, T = loc["bubbles"], tiles(path, index, loc["bubbles"])
    r = float(np.median([b["r"] for b in bubbles])) if bubbles else max(render.page_size(path, index)) * .008
    chunks = [bubbles[i:i + 20] for i in range(0, len(bubbles), 20)]
    progress("Claude is reading the drawing", .28)
    with ThreadPoolExecutor(6) as ex:
        jobs = {ex.submit(pass_a, path, index, run, c): ("a", f"crop sheet {i + 1}") for i, c in enumerate(chunks)}
        jobs |= {ex.submit(pass_b, path, index, run, i, t, loc["texts"]): ("b", f"tile {i + 1}") for i, t in enumerate(T)}
        for n, f in enumerate(as_completed(jobs)):
            kind, name = jobs[f]
            try:
                A.update(f.result()) if kind == "a" else B.append(f.result())
            except llm.LLMError as e:
                warnings.append(f"{name} was not read: {e}")
            progress(f"Claude is reading the drawing ({n + 1} of {len(jobs)})", .28 + .5 * (n + 1) / len(jobs))
    B.sort(key=lambda res: next((it["tile"] for v in res.values() for it in v), 0))

    rows = merge(loc, A, B, C, r)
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
        rows = merge(loc, A, B, C, r)
    for i, row in enumerate(rows):
        row["id"] = f"{row['list'][0]}{i + 1}"

    sheet = {}
    if B:
        progress("Following lines and loops", .88)
        try:
            sheet = pass_d(path, index, run, rows)
        except llm.LLMError as e:
            warnings.append(f"Services and from/to were not filled in: {e}")
    return rows, sheet, warnings


def pass_d(path, index, run, rows):
    W, H = render.page_size(path, index)
    s = min(2540 / max(W, H), (4700 * 784 / (W * H)) ** .5)
    listing = []
    for x in rows:
        if x["list"] in ("instruments", "valves", "lines", "equipment", "nozzles", "connectors") and x["bbox"]:
            f = x["fields"]
            name = f.get("tag") or f.get("number") or f.get("mark") or f.get("text") or f"({f.get('type', '')} valve)"
            cx, cy = _center(x["bbox"])
            listing.append(f"{x['id']} {x['list'][:-1]} {name} @{int(cx * s)},{int(cy * s)}")
    schema = SHEET_SCHEMA
    res = llm.ask(run, "sheet", SHEET_SYSTEM, [llm.image_block(render.image(path, index, s)), {"type": "text", "text": "ROWS:\n" + "\n".join(listing)}],
                  schema, max_tokens=24000)
    by = {x["id"]: x for x in rows}
    for ln in res["lines"]:
        x = by.get(ln["id"])
        if x and x["list"] == "lines":
            x["fields"].update({"from": ln["from_"], "to": ln["to"], "fluid": ln["fluid"]})
    loops = {_clean(q["number"]): q for q in res["loops"]}
    for x in rows:
        q = loops.get(_clean(x["fields"].get("loop", "")))
        if q and x["list"] in ("instruments", "valves"):
            x["fields"]["service"] = q["service"]
            if x["list"] == "instruments":
                x["fields"]["connected_to"] = q["connected_to"]
    return res["sheet"]
