import { nW } from "./theme";
import type { GNode } from "./types";

export type Pt = [number, number];

export const outAnchor = (n: GNode): Pt => [n.x + nW(n), n.cy];
export const inAnchor = (n: GNode): Pt => [n.x, n.cy];

/** Horizontal S-curve between two anchors. */
export function bezier(p: Pt, q: Pt): string {
  const dx = Math.max(40, (q[0] - p[0]) * 0.5);
  return `M${p[0]} ${p[1]} C${p[0] + dx} ${p[1]} ${q[0] - dx} ${q[1]} ${q[0]} ${q[1]}`;
}

/** Loop out to the right and back — for messages between nodes in the same column. */
export function sideArc(p: Pt, q: Pt): string {
  const k = 70 + Math.abs(p[1] - q[1]) * 0.3;
  return `M${p[0]} ${p[1]} C${p[0] + k} ${p[1]} ${q[0] + k} ${q[1]} ${q[0]} ${q[1]}`;
}
