import type { GNode, Kind } from "./types";

/** Accent colour per node kind (CSS variables from styles.css). */
export const KCOL: Record<Kind, string> = {
  session: "var(--run)",
  step: "var(--run)",
  agent: "var(--agent)",
  tool: "var(--tool)",
  llm: "var(--llm)",
};

/** Card width per kind, px. */
export const WIDTH: Record<Kind, number> = { session: 118, step: 252, agent: 252, tool: 224, llm: 236 };

export const nW = (n: GNode): number => WIDTH[n.kind] ?? 252;
export const nH = (n: GNode): number => (n.kind === "session" ? 118 : 48);

export function dotColor(n: GNode): string {
  if (n.status === "done") return "var(--done)";
  if (n.status === "error") return "var(--err)";
  if (n.status === "waiting") return "var(--wait)";
  return KCOL[n.kind];
}

export function borderColor(n: GNode): string {
  if (n.status === "done") return "#3a4f94";
  if (n.status === "error") return "var(--err)";
  if (n.status === "waiting") return "#465082";
  return KCOL[n.kind];
}

export function edgeColor(n: GNode): string {
  if (n.status === "done") return "#5f78c8";
  if (n.status === "error") return "var(--err)";
  if (n.status === "waiting") return "#58628f";
  return KCOL[n.kind];
}
