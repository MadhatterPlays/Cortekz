"""Drawing checks. Plain rules over the reviewed rows, so every finding can be explained and none costs money.
Checks say what to look at; the drawing may well be right."""
import hashlib
import re
from collections import defaultdict

import numpy as np

from . import isa

OPEN = re.compile(r"\b(TBA|TBC|TBD|HOLD|LATER)\b", re.I)
TAGLIKE = re.compile(r"^[A-Z]{1,5}-\d{2,}[A-Z]?$")
LINELIKE = re.compile(r"^[^\s]{0,8}-[A-Z0-9]{1,5}-[A-Z0-9\-]*\d{3,}[A-Z0-9\-]*$")


def _c(b):
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def _d(a, b):
    (x, y), (u, v) = _c(a), _c(b)
    return float(np.hypot(x - u, y - v))


def _clean(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def run(rows, loc):
    rows = [r for r in rows if r["status"] != "rejected"]
    by = defaultdict(list)
    for r in rows:
        by[r["list"]].append(r)
    out = []

    def add(sev, group, title, detail, hits, bbox=None):
        key = hashlib.md5(f"{group}{title}{[h['id'] for h in hits]}{bbox}".encode()).hexdigest()[:10]
        out.append({"id": key, "severity": sev, "group": group, "title": title, "detail": detail,
                    "rows": [h["id"] for h in hits], "bbox": bbox or (hits[0]["bbox"] if hits else None)})

    inst, valves = by["instruments"], by["valves"]
    letters = lambda r: isa.split(r["fields"].get("tag", ""))[0]
    size = float(np.median([b["r"] for b in loc["bubbles"]])) if loc["bubbles"] else 15.0

    # 1 duplicate tags (an interlock diamond may repeat: it is a reference, not a device)
    seen = defaultdict(list)
    for r in inst + [v for v in valves if v["fields"]["tag"]]:
        if r["fields"]["tag"] and letters(r) not in ("I", ""):
            seen[r["fields"]["tag"]].append(r)
    for tag, rs in seen.items():
        if len(rs) > 1:
            add("error", "Duplicate tags", f"{tag} appears {len(rs)} times", "A tag should identify one device.", rs)

    # 2 loops
    loops = defaultdict(list)
    for r in inst:
        var = letters(r)[:1]
        if r["fields"]["loop"] and letters(r) != "I" and var not in ("Z", "S"):
            loops[(var, r["fields"]["loop"])].append(r)
    finals = {(letters(v)[:1], v["fields"]["loop"]) for v in valves if v["fields"]["tag"]}
    for (var, num), rs in loops.items():
        L = {letters(r) for r in rs}
        name = f"{isa.FIRST.get(var, var)} loop {num}"
        measures = any(re.search(r"T|E|G", x[1:]) for x in L)
        control = [r for r in rs if "C" in letters(r)[1:]]
        shown = any(re.search(r"I|G|R|C", x[1:]) for x in L if not x.endswith("IT")) or control
        if control and not measures:
            add("warning", "Incomplete loops", f"{name}: controller without a measurement", "No transmitter, element or gauge with this loop number is on this sheet.", rs)
        if control and valves and (var, num) not in finals:
            add("warning", "Incomplete loops", f"{name}: controller without a control valve", "No valve with this loop number was found; it may be on another sheet.", control)
        if measures and not shown:
            add("warning", "Incomplete loops", f"{name}: transmitter with no indicator or controller", "The signal does not appear to go anywhere on this sheet.", rs)
        for alarm, sw in (("AHH", "SHH"), ("ALL", "SLL")):
            if any(x.endswith(alarm) for x in L) != any(x.endswith(sw) for x in L):
                add("warning", "Incomplete loops", f"{name}: trip and alarm do not match", f"Expected both ...{alarm} and ...{sw}.", rs)
    for (var, num) in finals:
        if var in "PLTF" and not any("C" in letters(r)[1:] for r in loops.get((var, num), [])):
            vs = [v for v in valves if v["fields"]["loop"] == num and letters(v)[:1] == var and v["fields"]["type"] == "control"]
            if vs:
                add("warning", "Incomplete loops", f"{vs[0]['fields']['tag']}: control valve without a controller", "No controller with this loop number was found.", vs)

    # 3 shutdown and blowdown valves
    for v in valves:
        if v["fields"]["type"] in ("shutdown", "blowdown") and v["fields"]["tag"]:
            num, tag = v["fields"]["loop"], v["fields"]["tag"]
            mates = {letters(r) for r in inst if r["fields"]["loop"] == num}
            miss = [n for n, ok in (("solenoid (SY)", any(m in ("SY", "XY", "UY", "HY") for m in mates)),
                                    ("open/closed switches (ZSH and ZSL)", {"ZSH", "ZSL"} <= mates or {"ZSO", "ZSC"} <= mates)) if not ok]
            if miss:
                add("warning", "Shutdown valves", f"{tag}: no {' or '.join(miss)} shown", "On/off safety valves usually show both.", [v])
        if v["fields"]["type"] in ("shutdown", "blowdown", "control") and not v["fields"]["fail"]:
            add("warning", "Shutdown valves", f"{v['fields']['tag'] or 'Untagged valve'}: fail position not shown", "Expected FC, FO or FL beside the valve.", [v])

    # 4 relief valves
    psv = [v for v in valves if v["fields"]["type"] == "relief" or letters(v) in ("PSV", "PRV", "TSV", "RV")]
    for v in valves:
        if v["fields"]["lock"].upper() in ("LC", "CSC") and psv:
            p = min(psv, key=lambda q: _d(q["bbox"], v["bbox"]))
            if _d(p["bbox"], v["bbox"]) < 9 * size:
                add("error", "Relief valves", f"{p['fields']['tag'] or 'Relief valve'}: isolation valve is locked closed",
                    "The relief valve cannot protect the equipment while this valve is shut. Correct only if this is the standby of a spared pair with interlocked isolation; confirm.", [v, p])
    for p in psv:
        s = p["fields"].get("set_pressure", "")
        if not s or OPEN.search(s):
            add("warning", "Relief valves", f"{p['fields']['tag'] or 'Relief valve'}: set pressure {'is still open' if s else 'not found'}", (f"Drawn as: {s}. " if s else "") + "It is needed to check the relief case.", [p])
        near = [v for v in valves if v not in psv and _d(v["bbox"], p["bbox"]) < 7.5 * size and v["fields"]["type"] in ("ball", "gate") and v["fields"]["size"]
                and not v["fields"]["lock"] and not re.search(r"^(1/2|3/4|1)\"?$", v["fields"]["size"].strip())]
        if near:
            add("info", "Relief valves", f"{p['fields']['tag'] or 'Relief valve'}: nearby valve has no lock marking", "If it is in the relief path it should be locked open (LO).", near + [p])

    # 5 nozzles against the table and against lines
    z = by["nozzles"]
    if any(n["fields"]["in_table"] == "yes" for n in z):
        def parts(m):
            m = re.match(r"^([A-Z]+\d+)([A-Z](?:[/\-][A-Z])*)?$", m)
            return (m.group(1), set(_expand(m.group(2)))) if m else (None, set())
        names = [(n, *parts(n["fields"]["mark"])) for n in z]
        for n, base, suf in names:
            others = [o for o, b2, s2 in names if o is not n and base and b2 == base and (suf & s2 or not suf or not s2)]
            if n["fields"]["on_drawing"] == "no" and not any(o["fields"]["on_drawing"] == "yes" for o in others):
                add("warning", "Nozzles", f"{n['fields']['mark']} is in the nozzle table but was not found on the drawing", "Missing on the drawing, or missed by the reader.", [n])
            if n["fields"]["in_table"] == "no" and not any(o["fields"]["in_table"] == "yes" for o in others):
                add("warning", "Nozzles", f"{n['fields']['mark']} is on the drawing but not in the nozzle table", "", [n])

    # 6 off-page connectors
    blank = [c for c in by["connectors"] if not c["fields"]["drawing_ref"].strip()]
    if blank:
        add("warning", "Off-page connectors", f"{len(blank)} of {len(by['connectors'])} off-page arrows have no drawing number",
            "The continuation sheet cannot be found from: " + "; ".join(c["fields"]["text"] for c in blank), blank)

    # 7 lines
    seq = defaultdict(list)
    for ln in by["lines"]:
        f = ln["fields"]
        if f["sequence"]:
            seq[(f["service_code"], f["sequence"])].append(ln)
    for (svc, n), rs in seq.items():
        if len({_clean(r["fields"]["number"]) for r in rs}) > 1:
            add("warning", "Lines", f"Line {svc} {n} has {len(rs)} different numbers", " / ".join(r["fields"]["number"] for r in rs), rs)

    ends = " ".join(ln["fields"]["from"] + " " + ln["fields"]["to"] for ln in by["lines"]).upper()
    if ends.strip():
        def used(mark, text):
            stem = re.split(r"[/]", mark)[0]
            return re.search(rf"\b{re.escape(mark)}\b|\b{re.escape(stem)}\b", text)
        bare = [n for n in z if n["fields"]["on_drawing"] == "yes" and re.match(r"^N\d", n["fields"]["mark"]) and not used(n["fields"]["mark"], ends)]
        for n in bare:
            add("warning", "Lines", f"{n['fields']['mark']}: no numbered line found at this nozzle", "The pipe here may have no line number on the drawing, only an instrument may be connected, or the line was not followed correctly.", [n])

    # 8 open values
    fields = {"lines": ["number", "size", "spec"], "valves": ["size"], "equipment": ["details"], "nozzles": ["size"], "instruments": ["setpoint"]}
    for lst, keys in fields.items():
        hit = [r for r in by[lst] if any(OPEN.search(str(r["fields"].get(k, ""))) for k in keys)]
        if hit:
            add("info", "Open values", f"{len(hit)} {lst if len(hit) > 1 else lst.rstrip('s')} with TBA, TBC or HOLD",
                ", ".join(filter(None, [r["fields"].get("tag") or r["fields"].get("number") or r["fields"].get("mark") for r in hit]))[:400] or "Untagged: click to see them on the drawing.", hit)

    # 9 did we miss anything? Text that looks like a tag or line number but is in no row, and valve-like circles in no row.
    known = "|".join(_clean(str(v)) for r in rows for v in r["fields"].values())
    lost = defaultdict(list)
    if by["lines"] or valves:  # a local-only read has no such lists, so everything would look missed
        for t in loc["texts"]:
            s = t["text"].strip().upper()
            cx, cy = _c(t["bbox"])
            listed = any(b[0] - 1 <= cx <= b[2] + 1 and b[1] - 1 <= cy <= b[3] + 1 for r in by["lines"] for b in r.get("places") or [r["bbox"]] if b)
            if (TAGLIKE.match(s) or LINELIKE.match(s)) and _clean(s) not in known and not listed:
                lost[s].append(t)
    for ts in lost.values():
        add("warning", "Possibly missed", f'"{ts[0]["text"]}" is on the drawing but in no list',
            "Read by OCR, so it may be a misread of a listed item. Add a row if it is real.", [], ts[0]["bbox"])
    if valves:
        lost = [p for p in loc["plain_circles"] if p.get("valve") is not False and not any(r["bbox"] and np.hypot(_c(r["bbox"])[0] - p["cx"], _c(r["bbox"])[1] - p["cy"]) < 1.2 * size for r in valves + by["specials"])]
        for p in lost[:30]:
            add("warning", "Possibly missed", "Valve-like circle in no list", "Geometry found an empty circle here that no row covers.", [],
                [p["cx"] - p["r"], p["cy"] - p["r"], p["cx"] + p["r"], p["cy"] + p["r"]])
    order = {"error": 0, "warning": 1, "info": 2}
    out.sort(key=lambda c: order[c["severity"]])
    return out


def _expand(s):
    """'A-E' -> ABCDE, 'A/B' -> AB."""
    if not s:
        return ""
    m = re.match(r"^([A-Z])-([A-Z])$", s)
    return "".join(chr(c) for c in range(ord(m.group(1)), ord(m.group(2)) + 1)) if m else s.replace("/", "")
