import type { Store } from "./store";
import { nW } from "./theme";

/** x of each depth column; deeper levels continue every 276px. */
const COLX = [22, 196, 472, 748];
const ROW = 58;
const TOP = 30;

export interface Size {
  w: number;
  h: number;
}

/**
 * Tidy left-to-right tree: leaves take one row each, a parent sits on the row
 * of its first child, sessions are centred on their subtree. Children are
 * ordered by start time because OTel delivers them out of order.
 * Writes x / cy / depth / kids onto the nodes.
 */
export function layout(store: Store): Size {
  let row = 0;
  const startOf = (id: string) => store.nodes.get(id)?.startedAt ?? 1e15;

  const place = (id: string, depth: number): void => {
    const n = store.nodes.get(id);
    if (!n) return;
    n.depth = depth;
    n.x = depth < COLX.length ? COLX[depth] : COLX[3] + (depth - 3) * 276;
    n.kids = n.children.filter((c) => store.nodes.has(c)).sort((a, b) => startOf(a) - startOf(b));
    if (!n.kids.length) {
      n.cy = TOP + row * ROW + ROW / 2;
      row++;
    } else {
      for (const c of n.kids) place(c, depth + 1);
      const first = store.nodes.get(n.kids[0])!;
      const last = store.nodes.get(n.kids[n.kids.length - 1])!;
      n.cy = depth === 0 ? (first.cy + last.cy) / 2 : first.cy;
    }
    if (depth === 1) row += 0.35;
  };

  const shown = store.shown();
  for (const rid of shown ? [shown] : store.roots) {
    const start = row;
    place(rid, 0);
    if (row - start < 2.4) row = start + 2.4; // room for the session circle
    const r = store.nodes.get(rid);
    if (r) r.cy = Math.max(r.cy, TOP + start * ROW + 66);
    row += 0.6;
  }

  let w = 600;
  for (const n of store.nodes.values()) w = Math.max(w, n.x + nW(n) + 50);
  return { w, h: Math.max(TOP + row * ROW + 60, 200) };
}
