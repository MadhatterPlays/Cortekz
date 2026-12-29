"""Runs without a key and without network: Claude is replaced by a scripted stand-in on a drawing made here."""
import io
import json
import os
import re
import tempfile

os.environ["PID_DATA"] = tempfile.mkdtemp()
import openpyxl  # noqa: E402
import pymupdf  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from pid import app as webapp, checks, config, detect, extract, isa, llm, store  # noqa: E402

BUBBLES = [("PT", "101", "circle", 200, 150), ("PIC", "101", "dcs", 300, 150), ("LSHH", "205", "plc", 400, 150), ("I", "205", "diamond", 500, 150),
           ("TT", "300", "circle", 600, 150), ("TI", "300", "dcs", 600, 260)]


def drawing(rotate=0):
    d = pymupdf.open()
    pg = d.new_page(width=1190, height=842)
    R = 15
    for a, n, kind, x, y in BUBBLES:
        box = pymupdf.Rect(x - R, y - R, x + R, y + R)
        if kind in ("circle", "dcs"):
            pg.draw_circle((x, y), R)
        if kind in ("dcs", "plc"):
            pg.draw_rect(box)
        if kind in ("plc", "diamond"):
            pg.draw_polyline([(x, y - R), (x + R, y), (x, y + R), (x - R, y), (x, y - R)])
        pg.insert_text((x - 3.2 * len(a), y - 3), a, fontsize=8)
        pg.insert_text((x - 7, y + 9), n, fontsize=8)
    pg.draw_circle((800, 400), 6)
    for i in range(25):
        pg.insert_text((100 + 30 * (i % 5), 500 + 14 * (i // 5)), f"note{i}", fontsize=6)
    pg.insert_text((700, 380), '4"-PG-10-1001-A1', fontsize=8)
    pg.insert_text((850, 420), "PSV-900", fontsize=8)
    pg.set_rotation(rotate)
    return d.tobytes()


def fake(run, label, system, content, schema, **kw):
    text = content[-1]["text"]
    if label.startswith(("crops", "zoom")):
        ids = [int(x) for x in re.findall(r"\d+", text.split(":")[-1] if label.startswith("crops") else label)]
        order = sorted(range(6), key=lambda i: (round(BUBBLES[i][4] / 40), BUBBLES[i][3]))
        cells = []
        for i in ids:
            a, n = BUBBLES[order[i - 1]][:2]
            if label.startswith("crops") and a == "TT":
                n = "800"  # a misread the other readers must outvote
            cells.append({"cell": i, "letters": a, "number": n, "is_instrument": True})
        return {"cells": cells}
    if label.startswith(("valves", "types")):
        return {"cells": [{"cell": 1, "shape": "empty circle", "is_valve": True, "valve_type": "ball", "size": '2"', "lock": ""}]}
    if label.startswith("labels"):
        return {"cells": [{"cell": int(n), "text": '4"-PG-10-1001-A1'} for n in re.findall(r"\d+", text)[:1]]}
    if label.startswith("tile"):
        if label.startswith("tile 2"):
            raise llm.LLMError("tile 2: gateway returned 529")
        e = {k: [] for k in extract.TILE_KEYS}
        e["lines"] = [{"number": '4"-PG-10-1001-A1', "size": '4"', "service_code": "PG", "unit": "10", "sequence": "1001", "spec": "A1", "insulation": "",
                       "text_ids": [], "box": [10, 10, 60, 20], "unsure": False}]
        return e
    if label.startswith("sheet"):
        return {"sheet": {"title": "Test", "drawing_number": "", "revision": "", "plant": "", "status": ""}, "lines": [{"number": '4"-PG-10-1001-A1', "route": "", "from_": "V-1 N1", "to": "V-2", "fluid": "Gas"}],
                "loops": [{"key": "P-101", "service": "Gas pressure", "connected_to": "V-1"}]}
    return {"answer": "One.", "found": True, "cited_rows": ["i1", "nope"]}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(llm, "ask", fake)
    monkeypatch.setattr(webapp, "env", lambda: {"key": "x", "base": "", "model": "claude-sonnet-5-5", "budget": 20, "confirm": 100})
    return TestClient(webapp.app)


def wait(c, pid):
    import time
    for _ in range(600):
        if c.get(f"/api/projects/{pid}/progress").json().get("done"):
            return c.get(f"/api/projects/{pid}").json()
        time.sleep(.05)
    raise AssertionError("timed out")


def run(c, data=None):
    pid = c.post("/api/projects", files={"file": ("a.pdf", data or drawing())}).json()["id"]
    assert wait(c, pid)["state"] == "ready"
    assert c.post(f"/api/projects/{pid}/analyse", json={}).status_code == 200
    return pid, wait(c, pid)


@pytest.mark.parametrize("rotate", [0, 90, 270])
def test_symbols_found_on_rotated_pages(tmp_path, rotate):
    f = tmp_path / "d.pdf"
    f.write_bytes(drawing(rotate))
    loc = extract.local(str(f), 0, lambda *a: None)
    assert len(loc["bubbles"]) == 6
    if rotate == 0:
        assert {b["ocr_tag"]: detect.symbol_meaning(b) for b in loc["bubbles"]} == {
            "PT-101": "Field", "PIC-101": "DCS / shared display", "LSHH-205": "PLC / safety logic", "I-205": "Interlock logic",
            "TT-300": "Field", "TI-300": "DCS / shared display"}


def test_votes_failed_tile_review_undo_export(client):
    pid, p = run(client)
    tags = {r["fields"]["tag"]: r for r in p["rows"] if r["list"] == "instruments"}
    assert set(tags) == {"PT-101", "PIC-101", "LSHH-205", "I-205", "TT-300", "TI-300"}
    assert tags["PT-101"]["confidence"] == "high" and tags["TT-300"]["confidence"] == "medium"  # OCR and re-read outvote the misread
    assert "TT-800" in tags["TT-300"]["why"]
    assert tags["PT-101"]["fields"]["service"] == "Gas pressure"
    if len(extract.tiles(store.source(store.load(pid)), 0, store.load(pid)["local"]["bubbles"])) > 1:
        assert any("tile 2" in w for w in p["warnings"])  # a failed tile is reported, not hidden

    line = next(r for r in p["rows"] if r["list"] == "lines")
    assert line["confidence"] == "high" and line["fields"]["from"] == "V-1 N1"  # matched by number never by a row id
    assert [r["fields"]["size"] for r in p["rows"] if r["list"] == "valves"] == ['2"']
    rid = tags["TI-300"]["id"]
    r = client.patch(f"/api/projects/{pid}/rows/{rid}", json={"fields": {"tag": "LG-301"}}).json()["row"]
    assert r["status"] == "edited" and r["fields"]["function"] == "Level gauge" and r["fields"]["loop"] == "301" and r["original"]["tag"] == "TI-300"
    assert client.post(f"/api/projects/{pid}/analyse", json={}).status_code == 409  # never overwrite review work silently
    client.post(f"/api/projects/{pid}/undo")
    assert next(x for x in client.get(f"/api/projects/{pid}").json()["rows"] if x["id"] == rid)["fields"]["tag"] == "TI-300"

    client.post(f"/api/projects/{pid}/accept", json={"ids": [tags["PT-101"]["id"], tags["PIC-101"]["id"]]})
    assert client.post(f"/api/projects/{pid}/undo").json()["count"] == 2
    client.patch(f"/api/projects/{pid}/rows/{rid}", json={"status": "rejected"})
    added = client.post(f"/api/projects/{pid}/rows", json={"list": "instruments", "bbox": [1, 1, 9, 9], "fields": {"tag": "=1+1"}}).json()["row"]
    assert added["status"] == "accepted"
    wb = openpyxl.load_workbook(io.BytesIO(client.get(f"/api/projects/{pid}/export.xlsx").content))
    cells = [c for row in wb["Instruments"].iter_rows() for c in row]
    assert not any(c.data_type == "f" for c in cells) and any(c.value == "=1+1" for c in cells)
    assert not any(c.value == "TI-300" for c in cells) and any(c.value == "TI-300" for row in wb["Rejected"].iter_rows() for c in row)


def test_answers_only_cite_rows_that_exist(client):
    pid, p = run(client)
    ids = {r["id"] for r in p["rows"]}
    assert set(client.post(f"/api/projects/{pid}/ask", json={"question": "how many?"}).json()["cited_rows"]) <= ids


def test_bad_uploads_and_cross_site(client):
    assert client.post("/api/projects", files={"file": ("a.pdf", b"hello")}).status_code == 400
    assert client.post("/api/projects", files={"file": ("a.pdf", b"%PDF-1.4 broken")}).status_code == 400
    assert client.get("/api/projects/../../etc").status_code == 404
    assert client.post("/api/projects/abc/undo", headers={"origin": "http://evil.example"}).status_code == 403


def test_budget_and_cache(monkeypatch):
    r = llm.Run("p", "analysis", 0.0)
    monkeypatch.setattr(llm, "env", lambda: {"key": "x", "base": "http://127.0.0.1:9", "model": "claude-sonnet-5-5", "budget": 20, "confirm": 1})
    with pytest.raises(llm.BudgetError):
        llm.ask(r, "x", "s", [{"type": "text", "text": "q"}], extract.CROP_SCHEMA)
    assert config.cost("claude-sonnet-5-5", {"input_tokens": 1_000_000, "output_tokens": 100_000}) == pytest.approx(3)


def _r(i, lst, box, **f):
    return {**extract._row(lst, f, box, "high", ""), "id": str(i)}


def test_checks():
    V = dict(size="", line="", lock="", fail="FC", function="", loop="", service="", set_pressure="")
    I = dict(location="", service="", connected_to="", setpoint="", variable="", function="")
    rows = [_r(1, "instruments", [0, 0, 30, 30], tag="PT-1", loop="1", **I), _r(2, "instruments", [90, 0, 120, 30], tag="PT-1", loop="1", **I),
            _r(3, "instruments", [0, 90, 30, 120], tag="I-1", loop="1", **I), _r(4, "instruments", [90, 90, 120, 120], tag="I-1", loop="1", **I),
            _r(5, "valves", [200, 200, 220, 220], tag="PSV-9", type="relief", **V), _r(6, "valves", [230, 200, 250, 220], tag="", type="ball", **{**V, "lock": "LC"})]
    loc = {"bubbles": [{"r": 15}], "texts": [{"text": "XV-77", "bbox": [1, 1, 2, 2]}], "plain_circles": []}
    t = [f["title"] for f in checks.run(rows, loc)]
    assert "PT-1 appears 2 times" in t and not any("I-1 appears" in x for x in t)
    assert "PSV-9: isolation valve is locked closed" in t and "PSV-9: set pressure not found" in t
    assert any("XV-77" in x for x in t)


def test_isa():
    assert isa.describe("PDALL") == "Differential pressure alarm low-low"
    assert isa.split("20-PT-1001A") == ("PT", "1001", "A")
    assert isa.normalise("pit 30101") == "PIT-30101"


def test_conform_repairs_loose_answers():
    s = llm.strict(extract.SYMBOL_SCHEMA)
    d = llm.conform({"valves": [{"tag": None, "valve_type": "bowtie", "box": [1, 2.0, 3, 4]}, "junk"]}, s)
    assert d["instruments"] == [] and len(d["valves"]) == 1
    assert d["valves"][0]["valve_type"] == "other" and d["valves"][0]["tag"] == "" and d["valves"][0]["box"] == [1, 2, 3, 4]


def test_interlock_is_linked_to_the_valve_beside_it_only():
    row = lambda lst, tag, x, **f: {"list": lst, "bbox": [x, 0, x + 20, 20], "fields": {"tag": tag, "location": "", "type": "", "connected_to": "", **f}}
    a, b = (row("instruments", "I-1", x, location="Interlock logic") for x in (40, 900))
    extract.link_interlocks([a, b, row("valves", "SDV-1", 0, type="shutdown")], 10)
    assert "SDV-1" in a["fields"]["connected_to"] and b["fields"]["connected_to"] == ""


def test_line_ends_need_two_readings_that_agree():
    row = lambda n: {"list": "lines", "confidence": "high", "why": "ok", "fields": {"number": n}}
    q = lambda n, a, b: {"number": n, "from_": a, "to": b, "fluid": ""}
    rows = [row("L-1"), row("L-2")]
    extract.fill_ends(rows, {"lines": [q("L-2", "V-1 N3", "FLARE"), q("L-1", "P-1", "V-1")]}, {"lines": [q("L-1", "P-1", "V-9"), q("L-2", "N3", "TO FLARE")]})
    assert rows[0]["confidence"] == "medium" and "V-9" in rows[0]["why"]
    assert rows[1]["confidence"] == "high" and rows[1]["fields"]["from"] == "V-1 N3"


def test_blank_size_comes_from_touching_text_unless_a_neighbour_owns_it():
    v = lambda x, size: {"list": "valves", "bbox": [x, 0, x + 20, 20], "confidence": "high", "why": "ok", "fields": {"size": size}}
    text = lambda x, s: {"text": s, "bbox": [x, 0, x + 10, 10]}
    a, b, c = v(0, ""), v(200, ""), v(230, '3/4"')
    extract.fill_sizes([a, b, c], [text(21, "TBA"), text(219, '3/4"')], 20)
    assert a["fields"]["size"] == "TBA" and a["confidence"] == "medium"
    assert b["fields"]["size"] == ""


def test_a_short_gateway_dropout_is_waited_out(monkeypatch, tmp_path):
    from types import SimpleNamespace as NS
    tries = []

    class Stream:
        def __init__(self, **body): pass
        def __enter__(self):
            tries.append(1)
            if len(tries) < 3:
                raise llm.httpx.ConnectError("down")
            return self
        def __exit__(self, *a): return False
        def get_final_message(self):
            return NS(usage=NS(input_tokens=1, output_tokens=1), stop_reason="end_turn", content=[NS(type="text", text='{"word": "ready"}')])

    monkeypatch.setattr(llm, "WAITS", (0, 0, 0))
    monkeypatch.setattr(llm, "CACHE", tmp_path)
    monkeypatch.setattr(llm, "LEDGER", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(llm, "env", lambda: {"key": "k", "base": "http://localhost", "model": "claude-sonnet-5-5", "budget": 20, "confirm": 1})
    monkeypatch.setattr(llm, "_client", lambda base, key: NS(messages=NS(stream=Stream)))
    run = llm.Run("t", "t", 1)
    assert llm.ask(run, "x", "s", [{"type": "text", "text": "hi"}], llm.strict({"type": "object", "properties": {"word": {"type": "string"}}})) == {"word": "ready"}
    assert run.retried == 2 and run.calls == 1
