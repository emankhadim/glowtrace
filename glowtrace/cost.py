"""Token cost per step.

glowtrace never ships a price list: prices change every few weeks and differ
per contract. Give it yours, in USD per 1M tokens:

    {"gpt-4o-mini": {"input": 0.15, "output": 0.60},
     "llama3.1":    {"input": 0,    "output": 0}}

via `glowtrace serve --prices prices.json`, `glowtrace cost run.jsonl --prices …`
or the GLOWTRACE_PRICES environment variable. A model matches the longest key
it starts with, so "gpt-4o-mini" also prices "gpt-4o-mini-2024-07-18".
Spans that already carry a cost (gen_ai.usage.cost, llm.cost.total) keep it.
"""
from __future__ import annotations

import json
import os

Prices = dict[str, dict[str, float]]


def load_prices(path: str | None = None) -> Prices:
    path = path or os.environ.get("GLOWTRACE_PRICES")
    if not path:
        return {}
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    out: Prices = {}
    for model, p in raw.items():
        if model.startswith("_"):  # "_comment" and friends
            continue
        if not isinstance(p, dict):
            raise ValueError(f"price for {model!r} must look like {{\"input\": 0.15, \"output\": 0.6}}")
        out[model.lower()] = {"input": float(p.get("input", 0)), "output": float(p.get("output", 0))}
    return out


def price_for(prices: Prices, model: str | None) -> dict[str, float] | None:
    if not prices or not model:
        return None
    m = model.lower().split("/")[-1]  # "openai/gpt-4o" → "gpt-4o"
    best = max((k for k in prices if m.startswith(k)), key=len, default=None)
    return prices[best] if best else None


def cost_usd(prices: Prices, model: str | None, tokens_in: int | None, tokens_out: int | None) -> float | None:
    p = price_for(prices, model)
    if p is None or not (tokens_in or tokens_out):
        return None
    return round(((tokens_in or 0) * p["input"] + (tokens_out or 0) * p["output"]) / 1e6, 6)


class CostTagger:
    """Adds `cost` to node/update events that report tokens, remembering each node's model."""

    def __init__(self, prices: Prices):
        self.prices = prices
        self.models: dict[str, str] = {}

    def __call__(self, ev: dict) -> dict:
        if ev.get("type") not in ("node", "update") or not self.prices:
            return ev
        nid = ev.get("id")
        if ev.get("model"):
            self.models[nid] = ev["model"]
        if ev.get("cost") is None and (ev.get("tokens_in") or ev.get("tokens_out")):
            c = cost_usd(self.prices, self.models.get(nid), ev.get("tokens_in"), ev.get("tokens_out"))
            if c is not None:
                ev["cost"] = c
        if len(self.models) > 50_000:
            self.models.clear()
        return ev


def fmt_usd(c: float | None) -> str:
    if c is None:
        return "—"
    return f"${c:.4f}" if c < 1 else f"${c:,.2f}"
