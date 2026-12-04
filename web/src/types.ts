/**
 * The glowtrace event protocol. The same events come from the built-in demo,
 * from `glowtrace serve` over WebSocket (native tracer + OTLP mapper) and from
 * recorded .jsonl trace files.
 */

export type Kind = "session" | "step" | "agent" | "llm" | "tool";
export type Status = "waiting" | "running" | "done" | "error";

/** Optional timestamps (seconds since epoch) or a replay offset `t` (seconds). */
export interface Timing {
  ts?: number;
  start_ts?: number;
  end_ts?: number;
  t?: number;
}

/** Fields a node can carry; any of them may arrive later via `update`. */
export interface NodeFields {
  title?: string;
  status?: Status;
  role?: string;
  model?: string;
  system?: string;
  input?: string;
  output?: string;
  args?: unknown;
  result?: unknown;
  note?: string | null;
  attrs?: Record<string, unknown>;
  tokens?: number;
  tokens_in?: number;
  tokens_out?: number;
  /** USD, when the server knows prices (`glowtrace serve --prices`) or the span carried one */
  cost?: number;
}

export interface NodeEvent extends Timing, NodeFields {
  type: "node";
  id: string;
  kind?: Kind;
  parent?: string | null;
}

export interface UpdateEvent extends Timing, NodeFields {
  type: "update";
  id: string;
}

export interface MsgEvent extends Timing {
  type: "message";
  from: string;
  to: string;
  content?: string;
  label?: string | null;
  tokens?: number;
}

/** A folded span: the node disappears and its children move up to its parent. */
export interface RemoveEvent extends Timing {
  type: "remove";
  id: string;
}

export interface ResetEvent extends Timing {
  type: "reset";
}

export type GlowEvent = NodeEvent | UpdateEvent | MsgEvent | RemoveEvent | ResetEvent;

/** A node as the UI holds it. */
export interface GNode extends Omit<NodeFields, "title" | "status" | "tokens"> {
  id: string;
  kind: Kind;
  parent: string | null;
  children: string[];
  msgs: number[];
  title: string;
  status: Status;
  tokens: number;
  /** ms on the session clock */
  startedAt: number | null;
  endedAt: number | null;
  /** bumped on every change; the view re-renders a card when it moves */
  v: number;
  /** set on creation so the view can play the enter animation once */
  fresh: boolean;
  // ---- written by layout()
  x: number;
  cy: number;
  depth: number;
  kids: string[];
}

export interface Msg {
  i: number;
  from: string;
  to: string;
  content: string;
  label: string;
  tokens: number;
  t: number;
}

export type FeedItem =
  | { type: "node"; id: string; title: string; detail: string; d: string; t: number }
  | { type: "msg"; msg: number; fromTitle: string; toTitle: string; snippet: string; d: string; t: number };

export type Pin = { node: string } | { msg: number } | null;

export type Mode = "demo" | "live" | "trace";

export interface ScriptItem {
  t: number;
  ev: GlowEvent;
}
