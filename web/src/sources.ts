import type { GlowEvent, ScriptItem } from "./types";

/**
 * Parse a recorded trace: JSONL (one event per line, what `Copy trace` and
 * `Tracer(trace_file=…)` write) or a JSON array. Events are timed by `t`
 * (seconds from start) or by absolute `ts` / `start_ts`.
 * Returns the replay script and the epoch ms that start_ts/end_ts refer to.
 */
export function parseTrace(text: string): { script: ScriptItem[]; base: number } {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    raw = text.split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l));
  }
  const events = (Array.isArray(raw) ? raw : [raw]).filter(
    (e): e is GlowEvent => typeof e === "object" && e !== null && typeof (e as { type?: unknown }).type === "string",
  );
  const t0 = Math.min(...events.map((e) => e.start_ts ?? e.ts ?? Infinity));
  const script = events
    .map((ev) => {
      const t = ev.t ?? (ev.ts != null && Number.isFinite(t0) ? ev.ts - t0 : 0);
      const { t: _t, ts: _ts, ...rest } = ev;
      return { t, ev: rest as GlowEvent };
    })
    .sort((a, b) => a.t - b.t);
  return { script, base: Number.isFinite(t0) ? t0 * 1000 : 0 };
}

export interface LiveHandlers {
  onStatus: (text: string) => void;
  onOpen: () => void;
  onEvents: (events: GlowEvent[]) => void;
  /** reconnect automatically after a drop (when served by `glowtrace serve`) */
  autoReconnect: () => boolean;
}

/** WebSocket connection to `glowtrace serve` (/ws). */
export class LiveSource {
  private ws: WebSocket | null = null;
  private retry: number | undefined;

  constructor(private readonly h: LiveHandlers) {}

  connect(url: string): void {
    this.disconnect();
    try {
      const ws = new WebSocket(url);
      this.ws = ws;
      this.h.onStatus("connecting…");
      ws.onopen = () => {
        this.h.onStatus("● connected");
        this.h.onOpen();
      };
      ws.onmessage = (m) => {
        try {
          const data: unknown = JSON.parse(String(m.data));
          this.h.onEvents((Array.isArray(data) ? data : [data]) as GlowEvent[]);
        } catch {
          /* ignore malformed frames */
        }
      };
      ws.onerror = () => this.h.onStatus("Could not connect. Live mode needs `glowtrace serve` running (see README).");
      ws.onclose = () => {
        if (this.ws !== ws) return;
        this.h.onStatus("disconnected — retrying…");
        if (this.h.autoReconnect()) this.retry = window.setTimeout(() => this.connect(url), 2000);
      };
    } catch {
      this.h.onStatus("WebSocket blocked here — run glowtrace locally for live mode.");
    }
  }

  disconnect(): void {
    window.clearTimeout(this.retry);
    const ws = this.ws;
    this.ws = null;
    if (ws) {
      ws.onclose = null;
      ws.close();
    }
  }
}
