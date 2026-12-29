"""Score a project against the answer key:  uv run python eval/score.py <project id>
Reports what is missing and what is extra by name, so every number can be checked."""
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pid import store  # noqa: E402

p = store.load(sys.argv[1])
T = json.loads(Path(__file__).with_name("truth_hp_separator.json").read_text())
c = lambda s: re.sub(r"[^A-Z0-9/\-]", "", s.upper())
# Score what the pipeline produced, not what a reviewer corrected.
rows = [{**r, "fields": r["original"] or r["fields"]} for r in p["rows"] if r["located_by"] != "reviewer"]


def show(name, want, got):
    want, got = Counter(want), Counter(got)
    hit = sum((want & got).values())
    miss, extra = list((want - got).elements()), list((got - want).elements())
    print(f"{name}: {hit} of {sum(want.values())} correct; {len(miss)} missed {miss}; {len(extra)} wrong or extra {extra}")


ins = [r for r in rows if r["list"] == "instruments"]
show("Instrument bubbles", [t for t, v in T["instruments"].items() for _ in range(v["count"])], [r["fields"]["tag"] or "(blank)" for r in ins])
bad = [(r["fields"]["tag"], r["fields"]["location"]) for r in ins if r["fields"]["tag"] in T["instruments"] and T["instruments"][r["fields"]["tag"]]["location"] != r["fields"]["location"]]
print(f"Symbol meaning (field / DCS / logic) wrong: {len(bad)} {bad}")
show("Tagged in-line valves", T["inline"], [r["fields"]["tag"] for r in rows if r["list"] == "valves" and r["fields"]["tag"]])
show("Line numbers", map(c, T["lines"]), [c(r["fields"]["number"]) for r in rows if r["list"] == "lines"])
show("Nozzles", T["nozzles"], [r["fields"]["mark"] for r in rows if r["list"] == "nozzles"])
show("Equipment", T["equipment"], [r["fields"]["tag"] for r in rows if r["list"] == "equipment"])
print("Valves listed:", sum(r["list"] == "valves" for r in rows), Counter(r["fields"]["type"] for r in rows if r["list"] == "valves"))
tags = [(r["confidence"], r["fields"]["tag"] in T["instruments"]) for r in ins]
for k in ("high", "medium", "low"):
    n = [ok for conf, ok in tags if conf == k]
    print(f"  confidence {k}: {sum(n)} of {len(n)} tags correct")
