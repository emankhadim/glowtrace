import { esc, fmtTok, snip, sqlTables, tableList } from "./format";
import { bezier, inAnchor, outAnchor } from "./geometry";
import { layout, type Size } from "./layout";
import { particle } from "./particles";
import type { Store } from "./store";
import { borderColor, dotColor, edgeColor, nH, nW } from "./theme";
import type { GNode, Msg } from "./types";

const must = <T extends Element>(sel: string): T => {
  const el = document.querySelector<T>(sel);
  if (!el) throw new Error(`missing element ${sel}`);
  return el;
};

/** Draws the store as cards + glowing edges and animates messages. */
export class GraphView {
  readonly vp = must<HTMLDivElement>("#vp");
  private readonly sizer = must<HTMLDivElement>("#sizer");
  private readonly stage = must<HTMLDivElement>("#stage");
  private readonly edges = must<SVGSVGElement>("#edges");
  private readonly fx = must<SVGSVGElement>("#fx");
  private readonly els = new Map<string, HTMLDivElement>();
  private readonly renderedV = new Map<string, number>();

  zoom = 1;
  follow = true;
  /** nodes of the run on screen (null = all) */
  private vis: Set<string> | null = null;

  constructor(
    private readonly store: Store,
    private readonly elapsed: (n: GNode) => string,
    private readonly onPick: (id: string) => void,
  ) {}

  clear(): void {
    for (const el of this.els.values()) el.remove();
    this.els.clear();
    this.renderedV.clear();
    this.fx.innerHTML = "";
    this.edges.innerHTML = "";
  }

  drop(id: string): void {
    this.els.get(id)?.remove();
    this.els.delete(id);
    this.renderedV.delete(id);
  }

  measure(): Size {
    return layout(this.store);
  }

  render(): void {
    const dim = layout(this.store);
    this.stage.style.width = dim.w + "px";
    this.stage.style.height = dim.h + "px";
    this.stage.style.transform = `scale(${this.zoom})`;
    this.sizer.style.width = dim.w * this.zoom + "px";
    this.sizer.style.height = dim.h * this.zoom + "px";
    this.vis = this.store.visible();
    for (const n of this.store.nodes.values()) {
      if (this.shows(n.id)) this.renderNode(n);
      else this.els.get(n.id)?.style.setProperty("display", "none");
    }
    for (const rid of this.store.roots) {
      if (!this.shows(rid)) continue;
      // session circles summarise their subtree, so always refresh them
      const r = this.store.nodes.get(rid);
      if (r) {
        this.renderedV.delete(rid);
        this.renderNode(r);
      }
    }
    this.renderEdges(dim);
    this.followLatest();
  }

  private shows(id: string): boolean {
    return !this.vis || this.vis.has(id);
  }

  /** Refresh the ticking "running for" labels. */
  tick(): void {
    this.stage.querySelectorAll<HTMLElement>(".el").forEach((s) => {
      const n = this.store.nodes.get(s.dataset.id ?? "");
      if (n) s.textContent = this.elapsed(n);
    });
  }

  animate(m: Msg, speed: number): void {
    const a = this.store.nodes.get(m.from);
    const b = this.store.nodes.get(m.to);
    if (!a || !b || !this.shows(a.id) || !this.shows(b.id)) return;
    requestAnimationFrame(() =>
      particle(this.fx, a, b, speed, () => {
        const el = this.els.get(b.id);
        if (!el) return;
        el.classList.remove("ping");
        void el.offsetWidth; // restart the CSS animation
        el.classList.add("ping");
      }),
    );
  }

  // ------------------------------------------------------------------ internals
  private renderNode(n: GNode): void {
    let el = this.els.get(n.id);
    if (!el) {
      el = document.createElement("div");
      el.dataset.id = n.id;
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        this.onPick(n.id);
      });
      this.stage.appendChild(el);
      this.els.set(n.id, el);
    }
    const pinned = this.store.pinned !== null && "node" in this.store.pinned && this.store.pinned.node === n.id;
    el.className = `nd ${n.kind === "session" ? "root" : "card"} k-${n.kind} s-${n.status}${pinned ? " pinned" : ""}${n.fresh ? " enter" : ""}`;
    n.fresh = false;
    el.style.display = "";
    el.style.setProperty("--c", borderColor(n));
    el.style.setProperty("--d", dotColor(n));
    el.style.left = n.x + "px";
    el.style.top = n.cy - nH(n) / 2 + "px";
    if (n.kind !== "session") el.style.width = nW(n) + "px";

    if (this.renderedV.get(n.id) === n.v) return;
    this.renderedV.set(n.id, n.v);
    const timer = `<span class="el" data-id="${esc(n.id)}">${this.elapsed(n)}</span>`;

    if (n.kind === "session") {
      const sub = this.store.walk(n);
      const agents = sub.filter((x) => x.kind === "agent").length;
      const tok = sub.reduce((a, x) => a + (x.tokens || 0), 0);
      el.innerHTML = `<div class="ring"></div><div><div class="rt">${esc(snip(n.title, 18))}</div>
        <div class="rs">${n.status} · ${timer}<br>${agents} agent${agents === 1 ? "" : "s"}${tok ? ` · ${fmtTok(tok)} tok` : ""}</div></div>`;
      return;
    }
    let lead = '<span class="dot"></span>';
    if (n.kind === "step") {
      const p = this.store.get(n.parent);
      const idx = p ? (p.kids.length ? p.kids : p.children).indexOf(n.id) + 1 : 0;
      lead = `<span class="num">${idx || ""}</span>`;
    }
    const tables = n.kind === "tool" ? sqlTables(n.args ?? n.input) : [];
    const sub = [
      tables.length ? `⊞ ${esc(tableList(tables))}` : null,
      n.kind === "agent" && n.model ? esc(n.model) : null,
      n.status,
      n.startedAt != null ? timer : null,
      n.note ? esc(n.note) : null,
    ].filter(Boolean).join(" · ");
    const icon = n.kind === "tool" ? "⚙ " : n.kind === "llm" ? "✦ " : "";
    el.innerHTML = `${lead}<div class="t">${icon}${esc(n.title)}</div><div class="s">${sub}</div>${n.tokens ? `<span class="tk">${fmtTok(n.tokens)}</span>` : ""}`;
  }

  private renderEdges(dim: Size): void {
    let g = "";
    for (const n of this.store.nodes.values()) {
      const p = this.store.get(n.parent);
      if (!p || !this.shows(n.id)) continue;
      const d = bezier(outAnchor(p), inAnchor(n));
      const c = edgeColor(n);
      const cls = n.status === "running" ? "flow" : n.status === "waiting" ? "wait" : n.status === "done" ? "done" : "";
      if (n.status !== "waiting") g += `<path d="${d}" class="eg" style="stroke:${c}"/>`;
      g += `<path d="${d}" class="ec ${cls}" style="stroke:${c}"/>`;
    }
    this.edges.innerHTML = g;
    for (const s of [this.edges, this.fx]) {
      s.setAttribute("width", String(dim.w));
      s.setAttribute("height", String(dim.h));
    }
  }

  private followLatest(): void {
    if (!this.follow || !this.store.last) return;
    const n = this.store.nodes.get(this.store.last);
    this.store.last = null;
    if (!n || !this.shows(n.id)) return;
    const y = n.cy * this.zoom;
    const x = n.x * this.zoom;
    const vp = this.vp;
    if (y < vp.scrollTop + 40 || y > vp.scrollTop + vp.clientHeight - 60 || x + 200 > vp.scrollLeft + vp.clientWidth) {
      vp.scrollTo({ top: Math.max(0, y - vp.clientHeight * 0.4), left: Math.max(0, x - vp.clientWidth * 0.35), behavior: "smooth" });
    }
  }
}
