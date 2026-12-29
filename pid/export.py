"""Excel workbook: one sheet per list, each row with its picture, position and review history."""
import io

from openpyxl import Workbook
from openpyxl.drawing.image import Image as XImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import render

COLUMNS = {
    "instruments": [("tag", "Tag", 16), ("function", "Function", 30), ("variable", "Measured variable", 18), ("loop", "Loop", 10),
                    ("location", "Location / system", 22), ("service", "Service", 34), ("connected_to", "Connected to", 24), ("setpoint", "Set point / note", 18)],
    "valves": [("tag", "Tag", 16), ("type", "Type", 13), ("size", "Size", 9), ("line", "Line", 24), ("lock", "Lock", 8), ("fail", "Fails", 8),
               ("function", "Function", 26), ("service", "Service", 32), ("set_pressure", "Set pressure", 18)],
    "lines": [("number", "Line number", 28), ("size", "Size", 9), ("service_code", "Service code", 13), ("unit", "Unit", 8), ("sequence", "Sequence", 11),
              ("spec", "Pipe spec", 11), ("insulation", "Insulation", 11), ("from", "From", 32), ("to", "To", 32), ("fluid", "Fluid", 20)],
    "equipment": [("tag", "Tag", 16), ("name", "Name", 28), ("type", "Type", 26), ("details", "Data", 70)],
    "nozzles": [("mark", "Nozzle", 12), ("equipment", "Equipment", 16), ("size", "Size", 9), ("service", "Service", 32), ("on_drawing", "On drawing", 12), ("in_table", "In table", 10)],
    "connectors": [("text", "To / from", 44), ("drawing_ref", "Drawing", 26), ("direction", "Direction", 11)],
    "specials": [("item", "Item", 28), ("size", "Size", 10)],
}
HEAD = PatternFill("solid", fgColor="12344D")
LINE = Border(bottom=Side(style="thin", color="D9DEE3"))
CONF = {"high": "E3F3EA", "medium": "FFF4D6", "low": "FCE3DF"}


def _put(ws, r, c, v):
    cell = ws.cell(r, c)
    cell.value = v
    if isinstance(v, str):
        cell.data_type = "s"  # text read from a drawing must never run as a formula
    cell.alignment = Alignment(vertical="center", wrap_text=True)
    cell.border = LINE
    return cell


def _head(ws, titles):
    for i, (t, w) in enumerate(titles, 1):
        c = ws.cell(1, i, t)
        c.font, c.fill = Font(bold=True, color="FFFFFF"), HEAD
        c.alignment = Alignment(vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.row_dimensions[1].height = 24
    ws.freeze_panes = "B2"


def workbook(p, src, findings, pictures=True):
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    live = [r for r in p["rows"] if r["status"] != "rejected"]
    left = sum(r["status"] == "pending" for r in live)
    info = [("Sheet", p["name"]), *[(k.replace("_", " ").capitalize(), v) for k, v in p["sheet"].items() if v],
            ("Rows", len(live)), ("Not yet reviewed", left)]
    if left:
        info.append(("Warning", f"{left} rows have not been checked by an engineer."))
    for w in p["warnings"]:
        info.append(("Reading problem", w))
    for i, (k, v) in enumerate(info, 1):
        _put(ws, i, 1, k).font = Font(bold=True)
        _put(ws, i, 2, v)
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 22, 90

    for lst, cols in COLUMNS.items():
        rows = [r for r in live if r["list"] == lst]
        # Tagged valves with an actuator or relief duty belong on the instrument index as well.
        if lst == "instruments":
            rows = rows + [as_instrument(r) for r in live if is_inline(r)]
        if not rows:
            continue
        ws = wb.create_sheet(lst.capitalize())
        pic = pictures and lst in ("instruments", "valves", "equipment")
        _head(ws, [("On drawing", 15)] * pic + [(t, w) for _, t, w in cols] +
              [("Confidence", 12), ("Why", 34), ("Review", 11), ("Reviewer note", 26), ("Read as (before edit)", 28), ("X mm", 8), ("Y mm", 8)])
        for i, r in enumerate(rows, 2):
            if pic and r["bbox"]:
                b, m = r["bbox"], max(r["bbox"][2] - r["bbox"][0], r["bbox"][3] - r["bbox"][1]) * .35
                cx, cy, h = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2, max(b[2] - b[0], b[3] - b[1]) / 2 + m
                img = XImage(io.BytesIO(render.png(src, p["page"], 110 / (2 * h), [cx - h * 1.25, cy - h, cx + h * 1.25, cy + h])))
                img.width, img.height = 95, 76
                ws.add_image(img, f"A{i}")
                ws.row_dimensions[i].height = 60
            for j, (k, _, _) in enumerate(cols, 1 + pic):
                _put(ws, i, j, r["fields"].get(k, ""))
            n = len(cols) + pic
            _put(ws, i, n + 1, r["confidence"]).fill = PatternFill("solid", fgColor=CONF.get(r["confidence"], "FFFFFF"))
            changed = {k: v for k, v in (r["original"] or {}).items() if v != r["fields"].get(k)}
            for k, v in enumerate([r["why"], r["status"], r["note"], "; ".join(f"{a}: {b or '(blank)'}" for a, b in changed.items())], 2):
                _put(ws, i, n + k, v)
            if r["bbox"]:
                _put(ws, i, n + 6, round((r["bbox"][0] + r["bbox"][2]) / 2 * 25.4 / 72))
                _put(ws, i, n + 7, round((r["bbox"][1] + r["bbox"][3]) / 2 * 25.4 / 72))
        ws.auto_filter.ref = ws.dimensions
    if findings:
        ws = wb.create_sheet("Checks")
        _head(ws, [("Severity", 12), ("Group", 22), ("Finding", 60), ("Detail", 80), ("Dismissed", 11)])
        for i, f in enumerate(findings, 2):
            for j, v in enumerate([f["severity"], f["group"], f["title"], f["detail"], "yes" if f["id"] in p["dismissed"] else ""], 1):
                _put(ws, i, j, v)
    gone = [r for r in p["rows"] if r["status"] == "rejected"]
    if gone:
        ws = wb.create_sheet("Rejected")
        _head(ws, [("List", 14), ("Row", 40), ("Reviewer note", 50)])
        for i, r in enumerate(gone, 2):
            f = r["fields"]
            for j, v in enumerate([r["list"], f.get("tag") or f.get("number") or f.get("mark") or f.get("text") or f.get("item") or f.get("type", ""), r["note"]], 1):
                _put(ws, i, j, v)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def is_inline(r):
    return r["list"] == "valves" and bool(r["fields"].get("tag")) and r["fields"].get("type") in ("control", "shutdown", "blowdown", "relief")


def as_instrument(r):
    f = r["fields"]
    from . import isa
    return {**r, "fields": {**f, "variable": isa.variable(isa.split(f["tag"])[0]), "location": "Field, in line", "connected_to": f.get("line", ""),
                            "setpoint": f.get("set_pressure", "")}}
