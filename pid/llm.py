"""One door to Claude: disk cache, cost ledger, budget guard, JSON-schema output."""
import base64
import hashlib
import functools
import json
import re
import threading
import time

import anthropic
import httpx
import cv2

from .config import DATA, cost, env

CACHE = DATA / "llm_cache"
CACHE.mkdir(exist_ok=True)
LEDGER = DATA / "ledger.jsonl"
_lock = threading.Lock()


class LLMError(Exception):
    pass


class BudgetError(LLMError):
    pass


def ledger():
    if not LEDGER.exists():
        return []
    return [json.loads(x) for x in LEDGER.read_text().splitlines() if x.strip()]


def spent():
    return sum(e["cost"] for e in ledger())


class Run:
    """Accumulates the cost of one analysis or question and enforces its ceiling."""

    def __init__(self, project, kind, limit):
        self.project, self.kind, self.limit = project, kind, limit
        self.id = f"{kind}-{int(time.time() * 1000)}"
        self.cost = 0.0
        self.calls = self.cached = self.retried = 0


def image_block(rgb):
    ok, buf = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                        "data": base64.standard_b64encode(buf.tobytes()).decode()}}


def image_tokens(w, h):
    return -(-w // 28) * -(-h // 28)


def strict(schema):
    """Every object closed and every property required, as structured outputs need."""
    if isinstance(schema, dict):
        schema = {k: strict(v) for k, v in schema.items()}
        if schema.get("type") == "object":
            schema["additionalProperties"] = False
            schema["required"] = list(schema["properties"])
    return schema


def conform(data, schema):
    """Make data fit the schema: drop what is malformed, default what is missing."""
    t = schema.get("type")
    if t == "object":
        data = data if isinstance(data, dict) else {}
        return {k: conform(data.get(k), v) for k, v in schema["properties"].items()}
    if t == "array":
        inner = schema["items"]
        return [conform(x, inner) for x in data if isinstance(x, dict) or inner.get("type") != "object"] if isinstance(data, list) else []
    if t == "integer":
        return int(data) if isinstance(data, (int, float)) else 0
    if t == "boolean":
        return bool(data)
    data = "" if data is None else str(data)
    return data if data in schema.get("enum", [data]) else ("other" if "other" in schema["enum"] else schema["enum"][-1])


@functools.lru_cache(maxsize=2)
def _client(base, key):
    """One client for all threads, so connections are reused: the gateway drops some handshakes when many open at once."""
    return anthropic.Anthropic(base_url=base, api_key=key, timeout=300, max_retries=3)


WAITS = (3, 8, 15)  # seconds between attempts when the gateway does not answer


def ask(run, label, system, content, schema, max_tokens=16000, effort="low", model=None):
    cfg = env()
    model = model or cfg["model"]
    body = {"model": model, "max_tokens": max_tokens,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": content}],
            "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": strict(schema)}}}
    key = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    f = CACHE / f"{key}.json"
    if f.exists():
        with _lock:
            run.cached += 1
        return json.loads(f.read_text())["data"]
    if not cfg["key"]:
        raise LLMError("No API key: add ANTHROPIC_BASE_URL and ANTHROPIC_API_KEY to .env")
    with _lock:
        if run.cost >= run.limit:
            raise BudgetError(f"This run reached its ${run.limit:.2f} ceiling")
        if spent() >= cfg["budget"] * .98:
            raise BudgetError(f"The ${cfg['budget']:.0f} budget is used up")
    client = _client(cfg["base"], cfg["key"])
    t = time.time()
    def send(b):
        # The SDK's own retries are over in seconds; a gateway that drops out for longer needs these waits as well.
        for wait in (*WAITS, None):
            try:
                with client.messages.stream(**b) as s:
                    return s.get_final_message()
            except (anthropic.APIConnectionError, httpx.TransportError, anthropic.RateLimitError, anthropic.InternalServerError):
                if wait is None:
                    raise
                with _lock:
                    run.retried += 1
                time.sleep(wait)
    try:
        try:
            msg = send(body)
        except anthropic.BadRequestError as e:
            if not re.search(r"grammar|schema|output_config|format", str(e.message)):
                raise
            # The gateway refused the enforced format: ask for the same JSON in words and check it here.
            how = "\n\nAnswer with one JSON object only, matching this JSON schema:\n" + json.dumps(schema)
            msg = send({**body, "system": [{**body["system"][0], "text": system + how}], "output_config": {"effort": effort}})
    except anthropic.APIStatusError as e:
        raise LLMError(f"{label}: gateway returned {e.status_code}: {str(e.message)[:200]}") from e
    except (anthropic.APIConnectionError, httpx.TransportError) as e:
        raise LLMError(f"{label}: could not reach the gateway") from e
    u = msg.usage
    usage = {k: getattr(u, k, 0) or 0 for k in
             ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")}
    c = cost(model, usage)
    with _lock:
        run.cost += c
        run.calls += 1
        with LEDGER.open("a") as fh:
            fh.write(json.dumps({"time": time.time(), "run": run.id, "project": run.project, "kind": run.kind,
                                 "label": label, "model": model, **usage, "cost": round(c, 6),
                                 "seconds": round(time.time() - t, 1), "stop": msg.stop_reason}) + "\n")
    if msg.stop_reason != "end_turn":
        raise LLMError(f"{label}: no usable answer ({msg.stop_reason})")
    text = next((b.text for b in reversed(msg.content) if b.type == "text"), "")
    try:
        data = json.loads(text[text.index("{"):text.rindex("}") + 1])
    except ValueError as e:
        raise LLMError(f"{label}: answer was not valid JSON") from e
    data = conform(data, schema)
    f.write_text(json.dumps({"label": label, "model": model, "usage": usage, "data": data}))
    return data
