"""`glowtrace cost`: where the tokens (and money) of a run went."""
from __future__ import annotations

from .cost import fmt_usd
from .explain import _path, _subtree, build_nodes, duration, sessions


def cost_rows(events: list[dict], session: str | None = None) -> tuple[str, list[dict]]:
    nodes = build_nodes(events)
    sids = sessions(nodes)
    sid = session if session in nodes else (sids[-1] if sids else None)
    run = _subtree(nodes, sid) if sid else list(nodes.values())
    rows = [{"id": n["id"], "kind": n["kind"], "path": _path(nodes, n), "model": n.get("model") or "",
             "tokens_in": n.get("tokens_in"), "tokens_out": n.get("tokens_out"), "tokens": n.get("tokens") or 0,
             "cost": n.get("cost"), "seconds": duration(n)}
            for n in run if n["kind"] != "session" and (n.get("tokens") or n.get("cost") is not None)]
    rows.sort(key=lambda r: (r["cost"] or 0, r["tokens"]), reverse=True)
    return (nodes[sid]["title"] if sid else "trace"), rows


def cost_table(events: list[dict], session: str | None = None) -> str:
    title, rows = cost_rows(events, session)
    if not rows:
        return f"{title}: no token usage recorded.\n"
    total_t = sum(r["tokens"] for r in rows)
    costs = [r["cost"] for r in rows if r["cost"] is not None]
    total_c = sum(costs) if costs else None
    w = min(48, max(len(r["path"]) for r in rows))
    num = lambda v: f"{v:,}" if v is not None else "—"
    out = [f"{title}: {total_t:,} tokens" + (f" · {fmt_usd(total_c)}" if total_c is not None else
                                            "  (add --prices to see cost)"), "",
           f"{'step':<{w}}  {'model':<18} {'in':>8} {'out':>8} {'cost':>9} {'share':>6}"]
    for r in rows:
        share = (r["cost"] / total_c) if total_c else (r["tokens"] / total_t if total_t else 0)
        path = r["path"] if len(r["path"]) <= w else "…" + r["path"][-(w - 1):]
        out.append(f"{path:<{w}}  {r['model'][:18]:<18} {num(r['tokens_in']):>8} {num(r['tokens_out']):>8} "
                   f"{fmt_usd(r['cost']):>9} {share:>6.0%}")
    return "\n".join(out) + "\n"
