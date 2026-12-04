const ESC: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" };

/** HTML-escape anything (null/undefined become ""). */
export const esc = (s: unknown): string => String(s ?? "").replace(/[&<>"]/g, (c) => ESC[c]);

/** Collapse whitespace and cut to n characters with an ellipsis. */
export function snip(s: unknown, n: number): string {
  const t = String(s ?? "").replace(/\s+/g, " ").trim();
  return t.length > n ? t.slice(0, n - 1) + "…" : t;
}

/** Duration: 0.9s · 12s · 2m 05s */
export function fmtDur(ms: number | null | undefined): string {
  if (ms == null || ms < 0) return "";
  if (ms < 10_000) return (ms / 1000).toFixed(1) + "s";
  const s = Math.floor(ms / 1000);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

/** Clock: mm:ss */
export function fmtT(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

/** $0.0042 · $1.25 */
export const fmtUsd = (c: number | null | undefined): string =>
  c == null ? "—" : c < 1 ? "$" + c.toFixed(4) : "$" + c.toFixed(2);

export const fmtTok = (n: number | undefined): string => ((n ?? 0) >= 1000 ? ((n ?? 0) / 1000).toFixed(1) + "k" : String(n || 0));

/** Strings stay as-is, everything else is pretty JSON. */
export const asText = (v: unknown): string => (typeof v === "string" ? v : JSON.stringify(v, null, 2));

const SQL_HINT = /\b(select|insert|update|delete|merge|with)\b/i;
const NAME = String.raw`[\x60"\[]?[\w$]+[\x60"\]]?`;
const TABLE_RE = new RegExp(String.raw`\b(?:from|join|into|update)\s+((?:${NAME}\.){0,2}${NAME})`, "gi");
const NOT_TABLES = new Set(["select", "lateral", "unnest", "table", "values", "dual"]);

/**
 * Tables an SQL statement reads or writes (FROM / JOIN / INTO / UPDATE), in order,
 * without CTE names. Works on raw SQL or on tool arguments that contain it.
 */
export function sqlTables(v: unknown): string[] {
  if (v == null) return [];
  const text = asText(v).replace(/\\[ntr]/g, " "); // SQL inside JSON keeps "\n" escapes
  if (!SQL_HINT.test(text)) return [];
  const ctes = new Set([...text.matchAll(/\b([\w$]+)\s+as\s*\(/gi)].map((m) => m[1].toLowerCase()));
  const out: string[] = [];
  for (const m of text.matchAll(TABLE_RE)) {
    const before = text.slice(Math.max(0, (m.index ?? 0) - 40), m.index);
    if (/\b(extract|trim|substring|position|overlay)\s*\([^()]*$/i.test(before)) continue; // EXTRACT(year FROM d)
    const t = m[1].replace(/[\x60"\[\]]/g, "");
    if (NOT_TABLES.has(t.toLowerCase()) || ctes.has(t.toLowerCase()) || out.includes(t)) continue;
    out.push(t);
  }
  return out;
}

/** "orders, parts +2" */
export function tableList(tables: string[], n = 2): string {
  return tables.slice(0, n).join(", ") + (tables.length > n ? ` +${tables.length - n}` : "");
}
