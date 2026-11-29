import { bezier, inAnchor, outAnchor, sideArc } from "./geometry";
import { KCOL } from "./theme";
import type { GNode } from "./types";

const NS = "http://www.w3.org/2000/svg";
const TRAIL = 7;

/**
 * A glowing pulse travelling from node A to node B along the graph, with a
 * short comet tail. Pings the receiving card when it lands.
 */
export function particle(layer: SVGSVGElement, A: GNode, B: GNode, speed: number, onLand: () => void): void {
  let d: string;
  let reverse = false;
  if (A.depth < B.depth) d = bezier(outAnchor(A), inAnchor(B));
  else if (A.depth > B.depth) {
    d = bezier(outAnchor(B), inAnchor(A));
    reverse = true;
  } else d = sideArc(outAnchor(A), outAnchor(B));

  const color = KCOL[A.kind];
  const path = document.createElementNS(NS, "path");
  path.setAttribute("d", d);
  path.setAttribute("class", "ptrail");
  path.style.stroke = color;
  layer.appendChild(path);
  const length = path.getTotalLength();

  const dots = Array.from({ length: TRAIL }, (_, i) => {
    const c = document.createElementNS(NS, "circle");
    c.setAttribute("r", String(i ? Math.max(1, 3.4 - i * 0.4) : 4.4));
    c.style.fill = i ? color : "#fff";
    c.style.opacity = String(i ? 0.85 - i * 0.11 : 1);
    if (!i) c.style.filter = `drop-shadow(0 0 5px ${color}) drop-shadow(0 0 10px ${color})`;
    layer.appendChild(c);
    return c;
  });

  const duration = 1150 / Math.sqrt(speed);
  const t0 = performance.now();
  const step = (now: number) => {
    const p = Math.min(1, (now - t0) / duration);
    const e = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2; // ease-in-out
    dots.forEach((c, i) => {
      const q = Math.max(0, e - i * 0.022);
      const pt = path.getPointAtLength((reverse ? 1 - q : q) * length);
      c.setAttribute("cx", String(pt.x));
      c.setAttribute("cy", String(pt.y));
    });
    if (p < 1) {
      requestAnimationFrame(step);
      return;
    }
    path.style.opacity = "0";
    dots.forEach((c) => c.remove());
    setTimeout(() => path.remove(), 450);
    onLand();
  };
  step(t0);
}
