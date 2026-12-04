import { snip } from "./format";
import { KCOL, dotColor } from "./theme";
import type { FeedItem, GNode, GlowEvent, Msg, NodeEvent, NodeFields, Pin, UpdateEvent } from "./types";

const COPY_FIELDS = ["title", "role", "model", "system", "input", "output", "args", "result", "note", "attrs",
  "tokens_in", "tokens_out", "cost"] as const;
const FEED_MAX = 200;

/**
 * The graph state. Pure data, no DOM: the view subscribes through the
 * `on*` hooks. Times are milliseconds on the session clock, supplied by
 * the caller so the same store works for demo, live and replay.
 */
export class Store {
  nodes = new Map<string, GNode>();
  msgs: Msg[] = [];
  feed: FeedItem[] = [];
  roots: string[] = [];
  root: string | null = null;
  pinned: Pin = null;
  /** the run (session id) the graph shows; null = always the latest one */
  view: string | null = null;
  /** newest node worth scrolling to (consumed by the view) */
  last: string | null = null;

  onMessage?: (m: Msg) => void;
  onRemove?: (n: GNode) => void;
  onReset?: () => void;

  /**
   * @param now  session-clock time of this event (ms)
   * @param base epoch ms that start_ts / end_ts are measured from (0 = ignore them)
   */
  apply(ev: GlowEvent, now: number, base = 0): void {
    switch (ev.type) {
      case "reset":
        this.onReset?.();
        this.clear();
        return;
      case "remove":
        this.remove(ev.id);
        return;
      case "node":
        this.upsert(ev, now, base);
        return;
      case "update":
        this.update(ev, now, base);
        return;
      case "message":
        this.message(ev.from, ev.to, ev.content ?? "", ev.label ?? "", ev.tokens ?? 0, now);
        return;
    }
  }

  clear(): void {
    this.nodes = new Map();
    this.msgs = [];
    this.feed = [];
    this.roots = [];
    this.root = null;
    this.pinned = null;
    this.view = null;
    this.last = null;
  }

  /** Session id of the run on screen: the picked one, else the latest. */
  shown(): string | null {
    return this.view && this.nodes.has(this.view) ? this.view : this.root;
  }

  /** Ids of every node in the run on screen (null = no session yet, show all). */
  visible(): Set<string> | null {
    const r = this.get(this.shown());
    return r ? new Set(this.walk(r).map((n) => n.id)) : null;
  }

  get(id: string | null | undefined): GNode | undefined {
    return id == null ? undefined : this.nodes.get(id);
  }

  /** All nodes in a subtree, root included. */
  walk(n: GNode): GNode[] {
    const out: GNode[] = [];
    const go = (x: GNode) => {
      out.push(x);
      for (const c of x.children) {
        const k = this.nodes.get(c);
        if (k) go(k);
      }
    };
    go(n);
    return out;
  }

  totalTokens(): number {
    let t = 0;
    for (const n of this.nodes.values()) t += n.tokens || 0;
    for (const m of this.msgs) t += m.tokens || 0;
    return t;
  }

  /** Summed cost (USD) of a run's steps, or null when nothing in it was priced. */
  runCost(sessionId: string | null): number | null {
    const r = this.get(sessionId);
    let total: number | null = null;
    for (const n of r ? this.walk(r) : this.nodes.values()) {
      if (n.kind !== "session" && n.cost != null) total = (total ?? 0) + n.cost;
    }
    return total;
  }

  /** The session a node belongs to. */
  sessionOf(n: GNode): GNode | undefined {
    let cur: GNode | undefined = n;
    for (let i = 0; cur && cur.kind !== "session" && i < 100; i++) cur = this.get(cur.parent);
    return cur?.kind === "session" ? cur : undefined;
  }

  // ------------------------------------------------------------------ events
  private upsert(ev: NodeEvent, now: number, base: number): void {
    let n = this.nodes.get(ev.id);
    if (!n) {
      n = {
        id: ev.id, kind: ev.kind ?? "agent", parent: ev.parent ?? null, children: [], msgs: [],
        title: ev.id, status: "running", tokens: 0, startedAt: null, endedAt: null,
        v: 0, fresh: true, x: 0, cy: 0, depth: 0, kids: [],
      };
      // orphans hang off the latest session
      if (n.kind !== "session" && (n.parent == null || !this.nodes.has(n.parent)) && this.root) n.parent = this.root;
      this.nodes.set(n.id, n);
      this.get(n.parent)?.children.push(n.id);
      if (n.kind === "session") {
        this.roots.push(n.id);
        this.root = n.id;
      }
      this.last = n.id;
      this.merge(n, ev, now, base, true);
    } else {
      // a placeholder can learn its real parent / kind later (OTel sends children first)
      const newParent = ev.parent != null ? this.nodes.get(ev.parent) : undefined;
      if (newParent && ev.parent !== n.parent && n.kind !== "session") {
        const old = this.get(n.parent);
        if (old) old.children = old.children.filter((c) => c !== n!.id);
        n.parent = newParent.id;
        newParent.children.push(n.id);
      }
      if (ev.kind && ev.kind !== n.kind && n.kind !== "session") {
        n.kind = ev.kind;
        n.fresh = true;
      }
      this.merge(n, ev, now, base, false);
    }
    const quiet = n.title === "…" || (n.kind === "step" && this.get(n.parent)?.kind !== "session");
    if (!quiet) this.pushFeed({ type: "node", id: n.id, title: n.title, detail: `${n.kind} · ${n.status}`, d: dotColor(n), t: now });
  }

  private update(ev: UpdateEvent, now: number, base: number): void {
    const n = this.nodes.get(ev.id);
    if (!n) return;
    const before = n.status;
    this.merge(n, ev, now, base, false);
    if (n.status === "running" && before !== "running") this.last = n.id;
    if (ev.status == null && ev.note == null) return; // streaming text / title tweaks: not news
    const detail = `→ ${n.status}${ev.note ? " · " + ev.note : ""}`;
    this.pushFeed({ type: "node", id: n.id, title: n.title, detail, d: dotColor(n), t: now });
  }

  private remove(id: string): void {
    const n = this.nodes.get(id);
    if (!n) return;
    const p = this.get(n.parent);
    if (p) p.children = p.children.filter((c) => c !== id);
    for (const c of n.children) {
      const k = this.nodes.get(c);
      if (!k) continue;
      k.parent = n.parent;
      p?.children.push(c);
    }
    this.nodes.delete(id);
    this.roots = this.roots.filter((r) => r !== id);
    if (this.view === id) this.view = null;
    if (this.pinned && "node" in this.pinned && this.pinned.node === id) this.pinned = null;
    this.onRemove?.(n);
  }

  private message(from: string, to: string, content: string, label: string, tokens: number, now: number): void {
    const m: Msg = { i: this.msgs.length, from, to, content, label, tokens, t: now };
    this.msgs.push(m);
    const a = this.nodes.get(from);
    const b = this.nodes.get(to);
    a?.msgs.push(m.i);
    if (to !== from) b?.msgs.push(m.i);
    this.pushFeed({
      type: "msg", msg: m.i, fromTitle: a?.title ?? from, toTitle: b?.title ?? to,
      snippet: snip(label || content, 70), d: a ? KCOL[a.kind] : "var(--run)", t: now,
    });
    this.onMessage?.(m);
  }

  private merge(n: GNode, ev: NodeFields & { start_ts?: number; end_ts?: number }, now: number, base: number, isNew: boolean): void {
    const target = n as unknown as Record<string, unknown>;
    const src = ev as Record<string, unknown>;
    for (const k of COPY_FIELDS) if (src[k] !== undefined) target[k] = src[k];
    if (n.title == null) n.title = n.id;
    if (ev.tokens != null) n.tokens = ev.tokens;
    const status = ev.status ?? (isNew ? "running" : undefined);
    if (status && (isNew || status !== n.status)) {
      n.status = status;
      if (status === "running" && n.startedAt == null) n.startedAt = now;
      if (status === "done" || status === "error") {
        if (n.startedAt == null) n.startedAt = now;
        n.endedAt = now;
      }
    }
    if (base) {
      if (ev.start_ts != null) n.startedAt = Math.max(0, ev.start_ts * 1000 - base);
      if (ev.end_ts != null) n.endedAt = Math.max(0, ev.end_ts * 1000 - base);
    }
    n.v++;
  }

  private pushFeed(f: FeedItem): void {
    this.feed.push(f);
    if (this.feed.length > FEED_MAX) this.feed.shift();
  }
}
