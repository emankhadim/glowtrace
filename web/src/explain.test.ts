import { describe, expect, it } from "vitest";
import { type Report, explainView } from "./explain";
import { Store } from "./store";
import type { GlowEvent } from "./types";

const report: Report = {
  session: "s", title: "run", status: "error", summary: "Failed at a › sql: it timed out.",
  duration_s: 3, tokens: 10, cost: 0.01, llm: null,
  findings: [
    { severity: "info", kind: "slow", node: "a", title: "a", path: "a", what: "slowest step", hint: "", cause: "" },
    { severity: "error", kind: "root_cause", node: "t", title: "sql", path: "a › sql", what: "tool 'sql' timed out\n  it was called with: <x>", hint: "Retry", cause: "timed out" },
  ],
};

describe("explainView", () => {
  it("offers a button, then shows errors first with links to their nodes", () => {
    expect(explainView(null, "s", false)).toBe("");
    expect(explainView(null, "s", true)).toContain('data-act="explain"');
    const html = explainView({ sid: "s", state: "done", report }, "s", true);
    expect(html.indexOf("timed out")).toBeLessThan(html.indexOf("slowest step"));
    expect(html).toContain('data-pin="t"');
    expect(html).toContain("&lt;x&gt;"); // escaped
    expect(html).toContain('data-act="explain-llm"');
    // a report for another run doesn't leak into this one
    expect(explainView({ sid: "other", state: "done", report }, "s", true)).not.toContain("timed out");
  });
});

describe("Store cost", () => {
  it("keeps split tokens and sums the run's cost", () => {
    const s = new Store();
    const evs: GlowEvent[] = [
      { type: "node", id: "s", kind: "session", title: "S" },
      { type: "node", id: "a", kind: "agent", parent: "s", model: "m" },
      { type: "update", id: "a", status: "done", tokens: 110, tokens_in: 100, tokens_out: 10, cost: 0.002 },
      { type: "node", id: "t", kind: "tool", parent: "a" },
      { type: "update", id: "t", status: "error", cost: 0.001 },
    ];
    evs.forEach((e, i) => s.apply(e, i));
    expect(s.get("a")!.tokens_in).toBe(100);
    expect(s.runCost("s")).toBeCloseTo(0.003);
    expect(s.sessionOf(s.get("t")!)!.id).toBe("s");
    const s2 = new Store();
    s2.apply({ type: "node", id: "x", kind: "session" }, 0);
    expect(s2.runCost("x")).toBeNull();
  });
});
