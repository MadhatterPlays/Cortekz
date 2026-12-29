import copy
import re
import threading
import time
import traceback
from pathlib import Path

from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import answer, checks, export, extract, isa, llm, render, store
from .config import env

app = FastAPI(title="P&ID Lists")
STATIC = Path(__file__).parent / "static"
progress = {}  # project id -> {"text", "value"}
MAX_UPLOAD = 60 * 1024 * 1024


@app.exception_handler(KeyError)
async def missing(_: Request, e: KeyError):
    return JSONResponse({"detail": "Not found"}, 404)


@app.exception_handler(llm.LLMError)
async def llm_failed(_: Request, e: llm.LLMError):
    return JSONResponse({"detail": str(e)}, 502)


@app.middleware("http")
async def same_origin(request: Request, call_next):
    """The server has no login, so refuse writes that another website could trigger in the user's browser."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and origin.split("://")[-1] != request.headers.get("host"):
        return JSONResponse({"detail": "Cross-site request refused"}, 403)
    r = await call_next(request)
    if not request.url.path.endswith(".png"):
        r.headers["Cache-Control"] = "no-store"
    return r


@app.get("/api/status")
def status():
    e = env()
    return {"key": bool(e["key"]), "model": e["model"], "budget": e["budget"], "confirm": e["confirm"], "spent": round(llm.spent(), 4)}


@app.get("/api/projects")
def projects():
    return store.all_projects()


@app.post("/api/projects")
def upload(file: UploadFile = File(...)):
    data = file.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "The file is larger than 60 MB")
    suffix = next((s for sig, s in ((b"%PDF", ".pdf"), (b"\x89PNG", ".png"), (b"\xff\xd8", ".jpg")) if sig in data[:1024] and
                   (sig == b"%PDF" or data.startswith(sig))), None)
    if not suffix:
        raise HTTPException(400, "Upload a PDF, PNG or JPG")
    name = re.sub(r"\.[A-Za-z]+$", "", Path(file.filename or "drawing").name)[:120]
    pid = store.create(name, data, suffix, 0)
    try:
        n = render.page_count(store.source(store.load(pid)))
        render.page_size(store.source(store.load(pid)), 0)
    except Exception:
        store.delete(pid)
        raise HTTPException(400, "This file could not be opened. It may be damaged or password-protected.")
    ids = [pid]
    for i in range(1, min(n, 30)):  # every page is its own sheet
        ids.append(store.create(f"{name} (page {i + 1})", data, suffix, i))
    for i in ids:
        threading.Thread(target=_prepare, args=(i,), daemon=True).start() if i == pid else None
    return {"id": pid, "pages": n}


def _prepare(pid):
    """Free local stage: symbols and text. Gives the cost estimate for the paid stage."""
    def tell(text, value):
        progress[pid] = {"text": text, "value": value}
    try:
        tell("Finding symbols", .02)
        p = store.load(pid)
        loc = extract.local(store.source(p), p["page"], tell)
        with store.lock(pid):
            p = store.load(pid)
            p["local"], p["state"] = loc, "ready"
            p["estimate"] = extract.estimate(store.source(p), p["page"], loc)
            store.save(pid, p)
    except Exception as e:
        traceback.print_exc()
        with store.lock(pid):
            p = store.load(pid)
            p["state"], p["warnings"] = "failed", [f"The drawing could not be read: {e}"]
            store.save(pid, p)
    finally:
        progress.pop(pid, None)


@app.post("/api/projects/{pid}/prepare")
def prepare(pid: str):
    p = store.load(pid)
    if not p["local"] and pid not in progress:
        progress[pid] = {"text": "Starting", "value": 0}
        threading.Thread(target=_prepare, args=(pid,), daemon=True).start()
    return {"ok": True}


@app.post("/api/projects/{pid}/analyse")
def analyse(pid: str, body: dict = Body(...)):
    p, cfg = store.load(pid), env()
    if not p["local"]:
        raise HTTPException(409, "The drawing is still being prepared")
    use_claude = bool(cfg["key"]) and not body.get("local_only")
    if use_claude and p["estimate"] > cfg["confirm"] and not body.get("confirmed"):
        raise HTTPException(402, f"This run is estimated at ${p['estimate']:.2f}. Confirm to continue.")
    if any(r["status"] != "pending" or r["original"] for r in p["rows"]) and not body.get("replace"):
        raise HTTPException(409, "This would replace rows you have already reviewed")
    with store.lock(pid):
        if pid in progress:
            raise HTTPException(409, "Already running")
        progress[pid] = {"text": "Starting", "value": .25}
    limit = max(cfg["confirm"], p["estimate"] * 1.5) if body.get("confirmed") else cfg["confirm"]
    threading.Thread(target=_analyse, args=(pid, limit, use_claude), daemon=True).start()
    return {"ok": True}


def _analyse(pid, limit, use_claude):
    def tell(text, value):
        progress[pid] = {"text": text, "value": value}
    run, t = llm.Run(pid, "analysis", limit), time.time()
    try:
        p = store.load(pid)
        if use_claude:
            loc = p["local"]
            rows, sheet, warnings = extract.analyse(store.source(p), p["page"], loc, run, tell)
        else:
            loc, r = p["local"], 1
            rows, sheet = extract.merge(p["local"], {}, [], {}, r), {}
            for i, row in enumerate(rows):
                row["id"] = f"{row['list'][0]}{i + 1}"
            warnings = ["Read without Claude: instrument bubbles only, tags from local OCR."]
        with store.lock(pid):
            p = store.load(pid)
            p.update(local=loc, rows=rows, sheet=sheet, warnings=warnings, state="done", history=[], dismissed=[],
                     cost=round(p["cost"] + run.cost, 4),
                     run={"cost": round(run.cost, 4), "calls": run.calls, "cached": run.cached, "retried": run.retried, "seconds": round(time.time() - t), "claude": use_claude})
            store.save(pid, p)
    except Exception as e:
        traceback.print_exc()
        with store.lock(pid):
            p = store.load(pid)
            p["warnings"] = [f"The analysis stopped: {e}"]
            store.save(pid, p)
    finally:
        progress.pop(pid, None)


@app.get("/api/projects/{pid}/progress")
def get_progress(pid: str):
    return progress.get(pid) or {"text": "", "value": 1, "done": True}


@app.get("/api/projects/{pid}")
def project(pid: str):
    p = store.load(pid)
    w, h = render.page_size(store.source(p), p["page"])
    loc = p.pop("local")
    p.pop("history")
    return {**p, "width": w, "height": h, "busy": pid in progress, "findings": checks.run(p["rows"], loc) if loc and p["rows"] else [],
            "local": {"bubbles": len(loc["bubbles"]), "texts": len(loc["texts"]), "source": loc["text_source"]} if loc else None,
            "columns": {k: [[a, b] for a, b, _ in v] for k, v in export.COLUMNS.items()}}


@app.delete("/api/projects/{pid}")
def remove(pid: str):
    if pid in progress:
        raise HTTPException(409, "Wait for the analysis to finish")
    store.delete(pid)
    return {"ok": True}


@app.get("/api/projects/{pid}/view.png")
def view(pid: str, x: float, y: float, w: float, h: float, px: int):
    """Any region at any sharpness: the viewer, thumbnails and row previews all use this."""
    p = store.load(pid)
    if w <= 0 or h <= 0:
        raise HTTPException(400, "Empty region")
    px = max(16, min(px, 5200))
    scale = min(px / w, 60, (24e6 / (w * h)) ** .5)
    return Response(render.png(store.source(p), p["page"], scale, [x, y, x + w, y + h]), media_type="image/png",
                    headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/projects/{pid}/thumb.png")
def thumb(pid: str):
    p = store.load(pid)
    w, h = render.page_size(store.source(p), p["page"])
    return Response(render.png(store.source(p), p["page"], 320 / max(w, h)), media_type="image/png")


def _findings(p):
    return checks.run(p["rows"], p["local"]) if p["local"] else []


@app.patch("/api/projects/{pid}/rows/{rid}")
def patch(pid: str, rid: str, body: dict = Body(...)):
    with store.lock(pid):
        p = store.load(pid)
        row = next((r for r in p["rows"] if r["id"] == rid), None)
        if not row:
            raise KeyError(rid)
        store.remember(p, rid, row)
        if "fields" in body:
            new = {k: str(v).strip()[:2000] for k, v in body["fields"].items() if k in row["fields"]}
            if any(row["fields"][k] != v for k, v in new.items()):
                row["original"] = row["original"] or copy.deepcopy(row["fields"])
                tag_changed = "tag" in new and new["tag"] != row["fields"]["tag"]
                same = {k for k in new if new[k] == row["fields"][k]}
                row["fields"].update(new)
                if tag_changed:  # keep the derived columns in step unless the user set them too
                    a, n, _ = isa.split(new["tag"])
                    for k, v in (("function", isa.describe(a)), ("variable", isa.variable(a)), ("loop", n)):
                        if k in row["fields"] and (k in same or k not in new):
                            row["fields"][k] = v
                row["status"] = "edited"
        if body.get("status") in ("pending", "accepted", "rejected", "edited"):
            row["status"] = "edited" if body["status"] == "accepted" and row["original"] else body["status"]
        if "note" in body:
            row["note"] = str(body["note"])[:1000]
        if isinstance(body.get("bbox"), list) and len(body["bbox"]) == 4:
            row["bbox"], row["located_by"] = [round(float(v), 1) for v in body["bbox"]], "reviewer"
        store.save(pid, p)
        return {"row": row, "findings": _findings(p)}


@app.post("/api/projects/{pid}/rows")
def add(pid: str, body: dict = Body(...)):
    lst = body.get("list")
    if lst not in export.COLUMNS:
        raise HTTPException(400, "Unknown list")
    with store.lock(pid):
        p = store.load(pid)
        f = {k: str(body.get("fields", {}).get(k, "")).strip()[:2000] for k, _, _ in export.COLUMNS[lst]}
        if lst == "valves":
            f["loop"] = isa.split(f["tag"])[1]
        if "tag" in f and "function" in f and not f["function"]:
            a, n, _ = isa.split(f["tag"])
            f.update(function=isa.describe(a), loop=n)
            if "variable" in f:
                f["variable"] = isa.variable(a)
        row = extract._row(lst, f, body.get("bbox"), "high", "Added by the reviewer", {}, "reviewer")
        row.update(id=f"n{int(time.time() * 1000)}", status="accepted")
        p["rows"].append(row)
        store.remember(p, row["id"], None)
        store.save(pid, p)
        return {"row": row, "findings": _findings(p)}


@app.post("/api/projects/{pid}/undo")
def undo(pid: str):
    with store.lock(pid):
        p = store.load(pid)
        if not p["history"]:
            raise HTTPException(409, "Nothing to undo")
        last = p["history"].pop()
        steps = [last]
        while last["batch"] and p["history"] and p["history"][-1]["batch"] == last["batch"]:
            steps.append(p["history"].pop())
        for h in steps:
            i = next((i for i, r in enumerate(p["rows"]) if r["id"] == h["row"]), None)
            if h["before"] is None:
                p["rows"].pop(i)
            else:
                p["rows"][i] = h["before"]
        store.save(pid, p)
        return {"id": last["row"], "rows": p["rows"], "count": len(steps), "findings": _findings(p)}


@app.post("/api/projects/{pid}/accept")
def accept_many(pid: str, body: dict = Body(...)):
    ids, batch = set(body.get("ids") or []), f"b{time.time()}"
    with store.lock(pid):
        p = store.load(pid)
        for r in p["rows"]:
            if r["id"] in ids and r["status"] == "pending":
                store.remember(p, r["id"], r, batch)
                r["status"] = "accepted"
        store.save(pid, p)
        return {"rows": p["rows"], "findings": _findings(p)}


@app.post("/api/projects/{pid}/dismiss")
def dismiss(pid: str, body: dict = Body(...)):
    with store.lock(pid):
        p = store.load(pid)
        d = set(p["dismissed"])
        d.symmetric_difference_update({str(body["id"])})
        p["dismissed"] = sorted(d)
        store.save(pid, p)
        return p["dismissed"]


@app.post("/api/projects/{pid}/ask")
def ask(pid: str, body: dict = Body(...)):
    q = str(body.get("question", "")).strip()[:1000]
    if not q:
        raise HTTPException(400, "Type a question")
    p = store.load(pid)
    if not p["rows"]:
        raise HTTPException(409, "Read the drawing first")
    run = llm.Run(pid, "question", .25)
    res = answer.ask(run, p, _findings(p), q, body.get("history") or [])
    return {**res, "cost": round(run.cost, 4)}


@app.get("/api/projects/{pid}/export.xlsx")
def export_xlsx(pid: str):
    p = store.load(pid)
    data = export.workbook(p, store.source(p), _findings(p))
    name = re.sub(r"[^\w\- ]", "_", p["name"]).strip() or "lists"
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name} lists.xlsx"'})


@app.get("/api/costs")
def costs():
    runs = {}
    for e in llm.ledger():
        r = runs.setdefault(e["run"], {"run": e["run"], "kind": e["kind"], "project": e["project"], "time": e["time"], "model": e["model"],
                                       "calls": 0, "cost": 0, "input": 0, "output": 0})
        r["calls"] += 1
        r["cost"] = round(r["cost"] + e["cost"], 5)
        r["input"] += e["input_tokens"] + e["cache_read_input_tokens"] + e["cache_creation_input_tokens"]
        r["output"] += e["output_tokens"]
    return sorted(runs.values(), key=lambda r: -r["time"])


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
