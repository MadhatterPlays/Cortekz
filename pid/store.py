"""Projects on disk: data/projects/<id>/{source.pdf, project.json}. One project is one sheet."""
import copy
import json
import re
import shutil
import threading
import time
import uuid

from .config import DATA

DIR = DATA / "projects"
DIR.mkdir(exist_ok=True)
_locks = {}
_guard = threading.Lock()


def lock(pid):
    with _guard:
        return _locks.setdefault(pid, threading.RLock())


def path(pid):
    if not re.fullmatch(r"[a-f0-9]{12}", pid):
        raise KeyError(pid)
    return DIR / pid


def create(name, data, suffix, page):
    pid = uuid.uuid4().hex[:12]
    d = path(pid)
    d.mkdir()
    (d / f"source{suffix}").write_bytes(data)
    save(pid, {"id": pid, "name": name, "file": f"source{suffix}", "page": page, "created": time.time(), "state": "new",
               "rows": [], "sheet": {}, "local": None, "warnings": [], "cost": 0, "dismissed": [], "history": []})
    return pid


def load(pid):
    f = path(pid) / "project.json"
    if not f.exists():
        raise KeyError(pid)
    with lock(pid):
        return json.loads(f.read_text())


def save(pid, p):
    with lock(pid):
        f = path(pid) / "project.json"
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(p))
        tmp.replace(f)


def source(p):
    return str(path(p["id"]) / p["file"])


def all_projects():
    out = []
    for d in DIR.iterdir():
        if (d / "project.json").exists():
            p = load(d.name)
            out.append({"id": p["id"], "name": p["name"], "state": p["state"], "created": p["created"], "rows": len(p["rows"]),
                        "reviewed": sum(r["status"] != "pending" for r in p["rows"])})
    return sorted(out, key=lambda p: -p["created"])


def delete(pid):
    shutil.rmtree(path(pid))


def remember(p, row_id, before, batch=None):
    """Undo step: the row as it was, or None if it did not exist."""
    p["history"] = p["history"][-999:] + [{"row": row_id, "before": copy.deepcopy(before), "time": time.time(), "batch": batch}]
