import os
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("PID_DATA", ROOT / "data"))
DATA.mkdir(parents=True, exist_ok=True)


def env():
    """Key and address come from .env as a pair. The shell is used only if .env has no key, so a key
    is never sent to an address that some other tool exported."""
    f = {k: v for k, v in dotenv_values(ROOT / ".env").items() if v}
    src = f if f.get("ANTHROPIC_API_KEY") else dict(os.environ)
    opt = {**os.environ, **f}
    return {"key": src.get("ANTHROPIC_API_KEY", ""), "base": src.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com",
            "model": opt.get("PID_MODEL", "claude-sonnet-5-5"), "budget": float(opt.get("PID_BUDGET_USD", 20)),
            "confirm": float(opt.get("PID_CONFIRM_USD", 1))}


# USD per million tokens: input, output, cache read, cache write
PRICES = {
    "claude-sonnet-5-5": (2, 10, .10, 2.5), "claude-sonnet-5-6": (2, 10, .10, 2.5),
    "claude-opus-5-5": (4, 20, .20, 5), "claude-opus-5-6": (4, 20, .20, 5),
    "claude-haiku-5-5": (.10, .50, .01, .125),
}


def cost(model, usage):
    i, o, r, w = PRICES.get(model, (5, 25, .5, 6.25))
    return (usage.get("input_tokens", 0) * i + usage.get("output_tokens", 0) * o
            + (usage.get("cache_read_input_tokens") or 0) * r
            + (usage.get("cache_creation_input_tokens") or 0) * w) / 1e6
