import { type ExplainState, explainView, fetchExplain } from "./explain";
import { asText, esc, fmtT, fmtTok, fmtUsd, sqlTables } from "./format";
import type { Store } from "./store";
import { KCOL, dotColor } from "./theme";
import type { GNode, Mode, Pin } from "./types";

type SectionKey = "sys" | "in" | "args" | "res" | "out" | "attrs";
const OPEN_BY_DEFAULT: SectionKey[] = ["sys", "in", "args", "res"];

/**
 * Right-hand panel: the live activity feed, or the details of a pinned
 * node / message. Re-renders only when what it shows changed, and keeps
 * the user's open <details> and scroll position across re-renders.
 */
export class Panel {
  private key = "";
  private lastFeedLen = 0;
  private explained: ExplainState | null = null;

  constructor(
    private readonly el: HTMLElement,
    private readonly store: Store,
    private readonly ctx: {
      mode: () => Mode;
      elapsed: (n: GNode) => string;
      pin: (p: Pin) => void;
      copy: (text: string) => void;
      /** base URL of the server API (`/api` under `glowtrace serve`), null when there is none */
      api: () => string | null;
    },
  ) {
    el.addEventListener("click", (e) => {
      const t = (e.target as HTMLElement).closest<HTMLElement>("[data-pin],[data-msg],[data-act],[data-copy]");
      if (!t || t.tagName === "SUMMARY") return;
      if (t.dataset.copy) {
        e.preventDefault();
        this.copySection(t.dataset.copy);
      } else if (t.dataset.act === "unpin") ctx.pin(null);
      else if (t.dataset.act === "explain" || t.dataset.act === "explain-llm") void this.explain(t.dataset.act === "explain-llm");
      else if (t.dataset.pin != null) ctx.pin({ node: t.dataset.pin });
      else if (t.dataset.msg != null) ctx.pin({ msg: Number(t.dataset.msg) });
    });
  }

  invalidate(): void {
    this.key = "";
  }

  render(): void {
    const sig = this.signature();
    if (sig === this.key) return;
    const prevKey = this.key;
    this.key = sig;
    const open = new Set([...this.el.querySelectorAll<HTMLElement>("details[open]")].map((d) => d.dataset.k));
    const scroll = this.el.scrollTop;
    const p = this.store.pinned;

    if (p && "msg" in p) this.el.innerHTML = this.messageView(p.msg);
    else if (p && "node" in p && this.store.nodes.has(p.node)) this.el.innerHTML = this.nodeView(this.store.nodes.get(p.node)!, open, prevKey);
    else this.el.innerHTML = this.feedView();
    this.el.scrollTop = scroll;
  }

  // ------------------------------------------------------------------ views
  private signature(): string {
    const p = this.store.pinned;
    if (!p) return "f" + this.store.feed.length;
    if ("node" in p) {
      const n = this.store.nodes.get(p.node);
      const e = this.explained;
      const es = e ? `${e.sid}:${e.state}:${e.state === "done" ? !!e.report.llm : ""}` : "";
      return n ? `n${n.id}:${n.v}:${n.msgs.length}:${n.children.length}:${es}` : "f" + this.store.feed.length;
    }
    return "m" + p.msg;
  }

  private feedView(): string {
    const feed = this.store.feed;
    const items = feed.slice(-120).reverse().map((f, i) => {
      const fresh = i === 0 && feed.length !== this.lastFeedLen ? "new" : "";
      const target = f.type === "msg" ? `data-msg="${f.msg}"` : `data-pin="${esc(f.id)}"`;
      const text = f.type === "msg"
        ? `<b>${esc(f.fromTitle)}</b> <span class="ar">→</span> <b>${esc(f.toTitle)}</b><br><span class="ar">${esc(f.snippet)}</span>`
        : `<b>${esc(f.title)}</b> <span class="ar">${esc(f.detail)}</span>`;
      return `<div class="fi ${fresh}" ${target} style="--d:${f.d}"><span class="ft">${fmtT(f.t)}</span><span class="fd"></span><span>${text}</span></div>`;
    }).join("");
    this.lastFeedLen = feed.length;
    const origin = location.origin && location.origin !== "null" ? location.origin : "http://localhost:4318";
    const empty = this.ctx.mode() === "live"
      ? `Connected. Point any OpenTelemetry exporter at <span class="mono">${esc(origin)}</span> (the OTLP default) and run your agents.`
      : "Waiting for events…";
    return `<div class="pbox"><div class="ph"><span>Live activity</span><span class="mono">${feed.length} events</span></div>
      <div class="hint">Click any node in the graph — or any line below — to pin it and see its prompts, tool args, outputs and messages.</div>
      <div class="feed">${items || `<div class="hint">${empty}</div>`}</div></div>`;
  }

  private messageView(i: number): string {
    const m = this.store.msgs[i];
    if (!m) return this.feedView();
    const a = this.store.nodes.get(m.from);
    const b = this.store.nodes.get(m.to);
    const from = esc(a?.title ?? m.from);
    const to = esc(b?.title ?? m.to);
    return `<div class="pbox"><div class="ph"><span>Pinned · message</span><button class="x" data-act="unpin">✕ back to live</button></div>
      <div class="ptitle"><span class="dot" style="--d:${a ? KCOL[a.kind] : "var(--run)"}"></span>${from} → ${to}</div>
      <div class="kv"><div>From</div><div class="link" data-pin="${esc(m.from)}">${from}</div>
      <div>To</div><div class="link" data-pin="${esc(m.to)}">${to}</div>
      <div>Sent at</div><div class="mono">T+${fmtT(m.t)}</div>${m.tokens ? `<div>Tokens</div><div>${m.tokens}</div>` : ""}
      ${m.label ? `<div>Label</div><div>${esc(m.label)}</div>` : ""}</div>
      <h4>Content</h4><details open data-k="mc"><summary>Full message<span class="sm">${m.content.length} chars</span></summary>
      <button class="btn copy" data-copy="msg">copy</button><pre>${esc(m.content)}</pre></details></div>`;
  }

  private nodeView(n: GNode, open: Set<string | undefined>, prevKey: string): string {
    const par = this.store.get(n.parent);
    const firstLook = !prevKey.startsWith(`n${n.id}:`);
    const rows: [string, string][] = [["Kind", n.kind]];
    if (n.role) rows.push(["Role", esc(n.role)]);
    if (n.model) rows.push(["Model", `<span class="mono">${esc(n.model)}</span>`]);
    rows.push(["Started", n.startedAt != null ? `<span class="mono">T+${fmtT(n.startedAt)}</span>` : "—"]);
    rows.push([n.endedAt != null ? "Took" : "Running for", `<span class="el" data-id="${esc(n.id)}">${this.ctx.elapsed(n) || "—"}</span>`]);
    const split = n.tokens_in != null || n.tokens_out != null
      ? ` <span class="sm2">(in ${(n.tokens_in ?? 0).toLocaleString()} · out ${(n.tokens_out ?? 0).toLocaleString()})</span>` : "";
    rows.push(["Tokens", n.kind === "session" ? fmtTok(this.store.totalTokens()) + " (all)" : n.tokens ? n.tokens.toLocaleString() + split : "—"]);
    const cost = n.kind === "session" ? this.store.runCost(n.id) : n.cost ?? null;
    if (cost != null) rows.push(["Cost", fmtUsd(cost) + (n.kind === "session" ? " (run)" : "")]);
    if (par) rows.push(["Parent", `<span class="link" data-pin="${esc(par.id)}">${esc(par.title)}</span>`]);
    if (n.note) rows.push(["Note", esc(n.note)]);
    rows.push(["ID", `<span class="mono">${esc(n.id)}</span>`]);
    const kv = rows.map(([k, v]) => `<div>${k}</div><div>${v}</div>`).join("");

    const section = (k: SectionKey, label: string, val: unknown): string => {
      if (val == null) return "";
      const text = asText(val);
      const isOpen = open.has(k) || (firstLook && (OPEN_BY_DEFAULT.includes(k) || (k === "out" && n.kind === "session")));
      return `<details data-k="${k}" ${isOpen ? "open" : ""}><summary>${label}<span class="sm">${text.length} chars</span></summary>
        <button class="btn copy" data-copy="${k}">copy</button><pre>${esc(text)}</pre></details>`;
    };

    const msgs = n.msgs.map((i) => {
      const m = this.store.msgs[i];
      const outgoing = m.from === n.id;
      const other = this.store.nodes.get(outgoing ? m.to : m.from);
      return `<details data-k="m${i}" ${open.has("m" + i) ? "open" : ""}><summary><span>${outgoing ? "↗ to" : "↙ from"} <b>${esc(other?.title ?? "parent")}</b></span>
        <span class="sm">T+${fmtT(m.t)}</span></summary><pre>${esc(m.content)}</pre></details>`;
    }).join("");

    const kids = n.children.map((id) => {
      const c = this.store.nodes.get(id);
      return c ? `<span class="chip" data-pin="${esc(id)}" style="--d:${dotColor(c)}"><i></i>${esc(c.title)}</span>` : "";
    }).join("");

    const tables = n.kind === "tool" ? sqlTables(n.args ?? n.input) : [];
    const tableChips = tables.map((t) => `<span class="chip tbl" title="${esc(t)}">⊞ ${esc(t)}</span>`).join("");

    const hasIO = n.system || n.input || n.args || n.output || n.result;
    const run = n.kind === "session" ? n : n.status === "error" ? this.store.sessionOf(n) : undefined;
    const diag = run && run.status !== "running" ? explainView(this.explained, run.id, this.ctx.api() != null) : "";
    return `<div class="pbox"><div class="ph"><span>Pinned · ${n.kind}</span><button class="x" data-act="unpin">✕ back to live</button></div>
      <div class="ptitle"><span class="dot" style="--d:${dotColor(n)}"></span><span>${esc(n.title)}</span><span class="spill" style="--d:${dotColor(n)}">${n.status}</span></div>
      <div class="kv">${kv}</div>
      ${diag}
      ${tables.length ? `<h4>Tables (${tables.length})${tables.length > 1 ? " · joined" : ""}</h4><div>${tableChips}</div>` : ""}
      ${hasIO ? "<h4>Prompts & I/O</h4>" : ""}
      ${section("sys", "System prompt", n.system)}
      ${section("in", n.kind === "session" ? "User request" : n.kind === "llm" ? "Prompt messages" : "Task / input prompt", n.input)}
      ${section("args", "Tool arguments", n.args)}${section("res", "Tool result", n.result)}
      ${section("out", n.kind === "llm" ? "Completion" : "Output", n.output)}
      ${n.attrs ? `<h4>Span attributes</h4>${section("attrs", `${Object.keys(n.attrs).length} attributes`, n.attrs)}` : ""}
      ${msgs ? `<h4>Messages (${n.msgs.length})</h4>${msgs}` : ""}
      ${kids ? `<h4>${n.kind === "agent" ? "Calls" : "Children"} (${n.children.length})</h4><div>${kids}</div>` : ""}</div>`;
  }

  private async explain(llm: boolean): Promise<void> {
    const api = this.ctx.api();
    const p = this.store.pinned;
    const n = p && "node" in p ? this.store.nodes.get(p.node) : undefined;
    const run = n && (n.kind === "session" ? n : this.store.sessionOf(n));
    if (!api || !run) return;
    const sid = run.id;
    this.explained = { sid, state: "loading", llm };
    this.render();
    try {
      this.explained = { sid, state: "done", report: await fetchExplain(api, sid, llm) };
    } catch (err) {
      this.explained = { sid, state: "failed", error: err instanceof Error ? err.message : String(err) };
    }
    this.render();
  }

  private copySection(k: string): void {
    const p = this.store.pinned;
    if (p && "msg" in p) {
      const m = this.store.msgs[p.msg];
      if (m) this.ctx.copy(m.content);
      return;
    }
    if (!p || !("node" in p)) return;
    const n = this.store.nodes.get(p.node);
    if (!n) return;
    const vals: Record<SectionKey, unknown> = { sys: n.system, in: n.input, args: n.args, res: n.result, out: n.output, attrs: n.attrs };
    const v = vals[k as SectionKey];
    if (v != null) this.ctx.copy(asText(v));
  }
}
