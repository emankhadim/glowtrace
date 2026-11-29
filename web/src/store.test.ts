import { describe, expect, it } from "vitest";
import { DEMO } from "./demo";
import { parseTrace } from "./sources";
import { Store } from "./store";
import type { GlowEvent } from "./types";

const run = (events: GlowEvent[], base = 0) => {
  const s = new Store();
  events.forEach((e, i) => s.apply(e, i * 100, base));
  return s;
};

describe("Store", () => {
  it("builds a tree and links messages to both ends", () => {
    const s = run([
      { type: "node", id: "s", kind: "session", title: "S" },
      { type: "node", id: "a", kind: "agent", parent: "s", title: "agent" },
      { type: "message", from: "s", to: "a", content: "do it" },
    ]);
    expect(s.get("s")!.children).toEqual(["a"]);
    expect(s.get("a")!.msgs).toEqual([0]);
    expect(s.get("s")!.msgs).toEqual([0]);
  });

  it("attaches orphans to the latest session", () => {
    const s = run([
      { type: "node", id: "s", kind: "session" },
      { type: "node", id: "x", kind: "tool", parent: "unknown" },
    ]);
    expect(s.get("x")!.parent).toBe("s");
  });

  it("re-parents and re-kinds a placeholder when the real span arrives", () => {
    const s = run([
      { type: "node", id: "s", kind: "session" },
      { type: "node", id: "p", kind: "step", parent: "s", title: "…" },
      { type: "node", id: "a", kind: "agent", parent: "s" },
      { type: "node", id: "p", kind: "agent", parent: "a", title: "researcher" },
    ]);
    expect(s.get("p")!.kind).toBe("agent");
    expect(s.get("p")!.parent).toBe("a");
    expect(s.get("s")!.children).toEqual(["a"]);
  });

  it("remove() folds a node: children move up to its parent", () => {
    let removed = "";
    const s = new Store();
    s.onRemove = (n) => (removed = n.id);
    const evs: GlowEvent[] = [
      { type: "node", id: "s", kind: "session" },
      { type: "node", id: "chain", kind: "step", parent: "s" },
      { type: "node", id: "llm", kind: "llm", parent: "chain" },
      { type: "remove", id: "chain" },
    ];
    evs.forEach((e) => s.apply(e, 0));
    expect(removed).toBe("chain");
    expect(s.get("llm")!.parent).toBe("s");
    expect(s.get("s")!.children).toEqual(["llm"]);
  });

  it("uses absolute span timings when a base is given", () => {
    const s = run([{ type: "node", id: "s", kind: "session", start_ts: 100.5, end_ts: 102, status: "done" }], 100_000);
    expect(s.get("s")!.startedAt).toBe(500);
    expect(s.get("s")!.endedAt).toBe(2000);
  });

  it("waiting steps have no start time until they run", () => {
    const s = new Store();
    s.apply({ type: "node", id: "s", kind: "session" }, 0);
    s.apply({ type: "node", id: "w", kind: "step", parent: "s", status: "waiting" }, 100);
    expect(s.get("w")!.startedAt).toBeNull();
    s.apply({ type: "update", id: "w", status: "running" }, 900);
    expect(s.get("w")!.startedAt).toBe(900);
  });

  it("replays the whole demo without orphans", () => {
    const s = run(DEMO.map((d) => d.ev));
    expect(s.roots).toEqual(["orch"]);
    expect([...s.nodes.values()].every((n) => n.kind === "session" || s.nodes.has(n.parent!))).toBe(true);
    expect(s.get("orch")!.status).toBe("done");
  });
});

describe("parseTrace", () => {
  it("reads JSONL with absolute timestamps", () => {
    const text = [
      JSON.stringify({ type: "node", id: "s", kind: "session", ts: 1000.5 }),
      JSON.stringify({ type: "update", id: "s", status: "done", ts: 1002 }),
    ].join("\n");
    const { script, base } = parseTrace(text);
    expect(base).toBe(1_000_500);
    expect(script.map((x) => x.t)).toEqual([0, 1.5]);
    expect("ts" in script[0].ev).toBe(false);
  });

  it("reads a JSON array with relative t and skips junk", () => {
    const { script } = parseTrace(JSON.stringify([{ type: "reset", t: 2 }, { nope: 1 }, { type: "node", id: "a", t: 1 }]));
    expect(script.map((x) => x.ev.type)).toEqual(["node", "reset"]);
  });
});
