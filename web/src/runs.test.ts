import { describe, expect, it } from "vitest";
import { sqlTables, tableList } from "./format";
import { layout } from "./layout";
import { Store } from "./store";
import type { GlowEvent } from "./types";

const run = (events: GlowEvent[]) => {
  const s = new Store();
  events.forEach((e, i) => s.apply(e, i * 100));
  return s;
};

const question = (n: number): GlowEvent[] => [
  { type: "node", id: `s${n}`, kind: "session", title: `q${n}`, input: `question ${n}` },
  { type: "node", id: `llm${n}`, kind: "llm", parent: `s${n}`, title: "chat" },
  { type: "node", id: `sql${n}`, kind: "tool", parent: `s${n}`, title: "run_sql" },
];

describe("runs", () => {
  it("shows only the latest run by default", () => {
    const s = run([...question(1), ...question(2), ...question(3)]);
    expect(s.shown()).toBe("s3");
    expect([...s.visible()!].sort()).toEqual(["llm3", "s3", "sql3"]);
  });

  it("can pin an older run, and falls back to the latest if it disappears", () => {
    const s = run([...question(1), ...question(2)]);
    s.view = "s1";
    expect(s.visible()!.has("sql1")).toBe(true);
    expect(s.visible()!.has("sql2")).toBe(false);
    s.apply({ type: "remove", id: "s1" }, 999);
    expect(s.shown()).toBe("s2");
  });

  it("keeps the graph the same height however many runs arrive", () => {
    const one = layout(run(question(1))).h;
    const ten = layout(run(Array.from({ length: 10 }, (_, i) => question(i + 1)).flat())).h;
    expect(ten).toBe(one);
  });
});

describe("sqlTables", () => {
  it("finds every joined table once, in order", () => {
    const sql = `SELECT p.plant, COUNT(*) FROM quality.defects d
      JOIN parts p ON p.id = d.part_id
      LEFT JOIN "plants" pl ON pl.id = p.plant_id
      INNER JOIN shifts s ON s.id = d.shift_id
      JOIN parts p2 ON p2.id = d.alt_part`;
    expect(sqlTables(sql)).toEqual(["quality.defects", "parts", "plants", "shifts"]);
  });

  it("reads SQL inside JSON tool arguments", () => {
    expect(sqlTables({ query: "select *\nfrom orders o\njoin customers c on c.id=o.cid" })).toEqual(["orders", "customers"]);
    expect(sqlTables('{"sql": "SELECT a FROM t1\\nJOIN t2 ON t1.x=t2.x"}')).toEqual(["t1", "t2"]);
  });

  it("skips CTE names, subqueries and EXTRACT(... FROM col)", () => {
    const sql = `WITH recent AS (SELECT * FROM events WHERE EXTRACT(year FROM created_at) = 2026)
      SELECT * FROM recent JOIN (SELECT id FROM users) u ON u.id = recent.uid`;
    expect(sqlTables(sql)).toEqual(["events", "users"]);
  });

  it("ignores text that is not SQL", () => {
    expect(sqlTables("I came from Munich to join the team")).toEqual([]);
    expect(sqlTables(undefined)).toEqual([]);
  });

  it("shortens long lists", () => {
    expect(tableList(["a", "b", "c", "d"])).toBe("a, b +2");
  });
});
