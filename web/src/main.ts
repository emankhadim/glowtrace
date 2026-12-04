import { DEMO } from "./demo";
import { esc, fmtDur, fmtT, fmtTok, snip } from "./format";
import { GraphView } from "./graph";
import { Panel } from "./panel";
import { LiveSource, parseTrace } from "./sources";
import { Store } from "./store";
import type { GNode, GlowEvent, Mode, Pin, ScriptItem } from "./types";

declare global {
  interface Window {
    /** injected by `glowtrace serve`: path of its event stream → start live */
    GLOWTRACE_WS?: string;
    /** set by `glowtrace serve`: where /api/explain lives */
    GLOWTRACE_API?: string;
  }
}

const $ = <T extends HTMLElement = HTMLElement>(sel: string): T => {
  const el = document.querySelector<T>(sel);
  if (!el) throw new Error(`missing element ${sel}`);
  return el;
};

const RESTART_DEMO_AFTER_MS = 7000;

/** Owns the session clock and the event source; wires store ↔ views ↔ controls. */
class App {
  readonly store = new Store();
  mode: Mode = "demo";
  simT = 0; // session clock, ms
  playing = true;
  speed = 1;
  script: ScriptItem[] = DEMO;
  idx = 0;
  endAt: number | null = null;
  liveStart = 0; // epoch ms the live clock counts from
  traceBase = 0; // epoch ms start_ts/end_ts refer to in replays
  recorded: GlowEvent[] = []; // every event seen, with `t` = session-clock seconds
  dirty = true;
  private runSig = "";
  /** live mode runs on the wall clock */
  get liveLike(): boolean {
    return this.mode === "live";
  }

  readonly graph: GraphView;
  readonly panel: Panel;
  readonly live: LiveSource;

  constructor() {
    const elapsed = (n: GNode) => (n.startedAt == null ? "" : fmtDur((n.endedAt ?? this.simT) - n.startedAt));
    this.graph = new GraphView(this.store, elapsed, (id) => this.pin({ node: id }));
    this.panel = new Panel($("#side"), this.store, {
      mode: () => this.mode,
      elapsed,
      pin: (p) => this.pin(p),
      copy: (t) => copy(t),
      // the explainer runs on the server, so it is there only for live runs under `glowtrace serve`
      api: () => (this.mode === "live" && window.GLOWTRACE_API ? window.GLOWTRACE_API : null),
    });
    this.live = new LiveSource({
      onStatus: (t) => ($("#liveMsg").textContent = t),
      onOpen: () => {
        this.clearStage();
        this.liveStart = 0;
        this.simT = 0;
      },
      onEvents: (evs) => evs.forEach((e) => this.ingest(e)),
      autoReconnect: () => !!window.GLOWTRACE_WS && this.mode === "live",
    });

    this.store.onMessage = (m) => this.graph.animate(m, this.speed);
    this.store.onRemove = (n) => this.graph.drop(n.id);
    this.store.onReset = () => this.clearStage();
  }

  // ------------------------------------------------------------------ events
  ingest(ev: GlowEvent): void {
    if (!ev || !ev.type) return;
    const stamp = ev.start_ts ?? ev.ts;
    if (this.liveLike && stamp) {
      if (!this.liveStart || ev.type === "reset") this.liveStart = stamp * 1000;
      this.simT = Math.max(this.simT, Date.now() - this.liveStart);
    }
    const now = this.liveLike && ev.ts && this.liveStart ? Math.max(0, ev.ts * 1000 - this.liveStart) : this.simT;
    const base = this.liveLike ? this.liveStart : this.mode === "trace" ? this.traceBase : 0;
    this.recorded.push({ ...ev, t: +(now / 1000).toFixed(2) });
    this.store.apply(ev, now, base);
    this.dirty = true;
  }

  pin(p: Pin): void {
    this.store.pinned = p;
    this.panel.invalidate();
    this.dirty = true;
  }

  clearStage(): void {
    this.graph.clear();
    this.store.clear();
    this.panel.invalidate();
    this.dirty = true;
  }

  restart(): void {
    this.clearStage();
    this.simT = 0;
    this.idx = 0;
    this.endAt = null;
    this.recorded = [];
    this.graph.vp.scrollTo({ top: 0, left: 0 });
  }

  // ------------------------------------------------------------------ loop
  private lastFrame = performance.now();
  private lastTick = 0;

  frame = (now: number): void => {
    const dt = now - this.lastFrame;
    this.lastFrame = now;
    if (this.liveLike) {
      if (this.liveStart) this.simT = Date.now() - this.liveStart;
    } else if (this.playing) {
      this.simT += dt * this.speed;
      while (this.idx < this.script.length && this.script[this.idx].t * 1000 <= this.simT) this.ingest(this.script[this.idx++].ev);
      if (this.idx >= this.script.length && this.script.length) {
        if (this.endAt == null) this.endAt = now;
        else if (this.mode === "demo" && now - this.endAt > RESTART_DEMO_AFTER_MS) this.restart();
      }
    }
    if (this.dirty) {
      this.dirty = false;
      this.graph.render();
      this.renderChrome();
      this.panel.render();
    }
    if (now - this.lastTick > 250) {
      this.lastTick = now;
      this.graph.tick();
      document.querySelectorAll<HTMLElement>("#side .el").forEach((s) => {
        const n = this.store.nodes.get(s.dataset.id ?? "");
        if (n && n.startedAt != null) s.textContent = fmtDur((n.endedAt ?? this.simT) - n.startedAt);
      });
      $("#clock").textContent = "T+" + fmtT(this.simT);
    }
    requestAnimationFrame(this.frame);
  };

  private renderChrome(): void {
    const c = { running: 0, waiting: 0, done: 0, error: 0 };
    const vis = this.store.visible();
    for (const n of this.store.nodes.values())
      if (n.kind !== "session" && n.title !== "…" && (!vis || vis.has(n.id))) c[n.status]++;
    $("#cRun").textContent = String(c.running);
    $("#cWait").textContent = String(c.waiting);
    $("#cDone").textContent = String(c.done);
    $("#cErr").textContent = String(c.error);
    $("#cMsg").textContent = String(this.store.msgs.length);
    $("#cTok").textContent = fmtTok(this.store.totalTokens());
    $("#replay").style.display = this.liveLike && this.recorded.length ? "" : "none";
    document.body.dataset.mode = this.mode;
    const root = this.store.get(this.store.shown());
    if (root) $("#sessTitle").textContent = root.input ? snip(root.input, 90) : root.title;
    this.renderRuns();
  }

  /** The run picker: one entry per session, newest first; "" follows the latest. */
  private renderRuns(): void {
    const pick = $<HTMLSelectElement>("#runPick");
    const roots = this.store.roots;
    const sig = roots.map((r) => {
      const n = this.store.get(r);
      return `${r}:${n?.status}:${n?.title}:${n?.input ? snip(n.input, 50) : ""}`;
    }).join("|") + "|" + this.store.view;
    if (sig === this.runSig) return;
    this.runSig = sig;
    pick.style.display = roots.length > 1 ? "" : "none";
    const label = (r: string, i: number) => {
      const n = this.store.get(r);
      const icon = n?.status === "error" ? "✕" : n?.status === "running" ? "●" : "✓";
      return `${icon} #${i + 1} · ${snip(n?.input || n?.title || r, 52)}`;
    };
    const opts = roots.map((r, i) => `<option value="${esc(r)}">${esc(label(r, i))}</option>`).reverse();
    pick.innerHTML = `<option value="">Latest run (${roots.length} total)</option>` + opts.join("");
    pick.value = this.store.view ?? "";
  }

  // ------------------------------------------------------------------ controls
  setMode(v: Mode | "pick-trace"): void {
    this.live.disconnect();
    $("#liveBox").style.display = v === "live" ? "flex" : "none";
    if (v === "demo") {
      this.mode = "demo";
      this.script = DEMO;
      this.restart();
    } else if (v === "live") {
      this.mode = "live";
      this.clearStage();
      this.simT = 0;
      this.liveStart = 0;
      $("#liveMsg").textContent = "Run `glowtrace serve`, then connect.";
    } else {
      $<HTMLInputElement>("#file").click();
    }
  }

  async loadTrace(file: File): Promise<void> {
    try {
      const { script, base } = parseTrace(await file.text());
      this.script = script;
      this.traceBase = base;
      this.mode = "trace";
      this.restart();
      toast(`Loaded ${script.length} events`);
    } catch {
      toast("Could not parse trace file");
      $<HTMLSelectElement>("#mode").value = this.mode;
    }
  }

  /** Switch from live to a replay of everything recorded so far. */
  replayLive(): void {
    if (!this.recorded.length) return;
    const base = this.liveStart;
    this.live.disconnect();
    this.script = this.recorded
      .map((ev) => ({ t: ev.t ?? 0, ev }))
      .sort((a, b) => a.t - b.t);
    this.traceBase = base;
    this.mode = "trace";
    $<HTMLSelectElement>("#mode").value = "trace";
    $("#liveBox").style.display = "none";
    $("#replay").style.display = "none";
    this.restart();
    this.speed = 0.5;
    $<HTMLSelectElement>("#speed").value = "0.5";
    toast(`Replaying ${this.script.length} events at ½× — or Pause + Next ▸ for one step at a time`);
  }

  /** Apply exactly one scripted event (works while paused). */
  stepOnce(): void {
    if (this.mode === "live" || this.idx >= this.script.length) return;
    const item = this.script[this.idx++];
    this.simT = Math.max(this.simT, item.t * 1000);
    this.ingest(item.ev);
  }

  bindControls(): void {
    const play = $("#play");
    play.onclick = () => {
      this.playing = !this.playing;
      play.textContent = this.playing ? "❚❚ Pause" : "▶ Play";
    };
    $("#next").onclick = () => {
      if (this.playing) play.click();
      this.stepOnce();
    };
    $("#replay").onclick = () => this.replayLive();
    $("#restart").onclick = () => {
      if (this.liveLike) {
        this.clearStage();
        this.liveStart = Date.now();
      } else this.restart();
    };
    const speed = $<HTMLSelectElement>("#speed");
    speed.onchange = () => (this.speed = Number(speed.value));
    const follow = $("#follow");
    follow.onclick = () => {
      this.graph.follow = !this.graph.follow;
      follow.classList.toggle("on", this.graph.follow);
    };
    $("#copyTrace").onclick = () => copy(this.recorded.map((e) => JSON.stringify(e)).join("\n"));
    document.querySelectorAll<HTMLElement>("[data-z]").forEach((b) => (b.onclick = () => {
      const g = this.graph;
      if (b.dataset.z === "+") g.zoom = Math.min(1.6, g.zoom + 0.1);
      else if (b.dataset.z === "-") g.zoom = Math.max(0.35, g.zoom - 0.1);
      else {
        const d = g.measure();
        g.zoom = Math.max(0.35, Math.min(1.2, (g.vp.clientWidth - 20) / d.w, (g.vp.clientHeight - 20) / d.h));
      }
      this.dirty = true;
    }));
    const mode = $<HTMLSelectElement>("#mode");
    mode.onchange = () => this.setMode(mode.value === "trace" ? "pick-trace" : (mode.value as Mode));
    const file = $<HTMLInputElement>("#file");
    file.onchange = () => {
      const f = file.files?.[0];
      if (f) void this.loadTrace(f);
      else mode.value = this.mode;
      file.value = "";
    };
    const runPick = $<HTMLSelectElement>("#runPick");
    runPick.onchange = () => {
      this.store.view = runPick.value || null;
      this.store.pinned = null;
      this.panel.invalidate();
      this.graph.vp.scrollTo({ top: 0, left: 0 });
      this.dirty = true;
    };
    $("#wsGo").onclick = () => this.live.connect($<HTMLInputElement>("#wsUrl").value.trim());
    this.graph.vp.addEventListener("click", (e) => {
      if ((e.target as HTMLElement).closest(".nd")) return;
      this.pin(null);
    });
  }

  boot(): void {
    this.bindControls();
    if (window.GLOWTRACE_WS) {
      const url = (location.protocol === "https:" ? "wss://" : "ws://") + location.host + window.GLOWTRACE_WS;
      $<HTMLInputElement>("#wsUrl").value = url;
      $<HTMLSelectElement>("#mode").value = "live";
      this.setMode("live");
      this.live.connect(url);
    }
    const vw = this.graph.vp.clientWidth;
    if (vw < 760) this.graph.zoom = Math.max(0.45, (vw - 10) / 1000);
    requestAnimationFrame(this.frame);
  }
}

function copy(text: string): void {
  try {
    navigator.clipboard.writeText(text).then(() => toast("Copied"), () => toast("Copy blocked here"));
  } catch {
    toast("Copy blocked here");
  }
}

let toastTimer: number | undefined;
function toast(text: string): void {
  const el = $("#toast");
  el.textContent = text;
  el.classList.add("show");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => el.classList.remove("show"), 1600);
}

const app = new App();
app.boot();
// handy for debugging from the console
(window as unknown as { glowtrace: App }).glowtrace = app;
