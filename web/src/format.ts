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

export const fmtTok = (n: number | undefined): string => ((n ?? 0) >= 1000 ? ((n ?? 0) / 1000).toFixed(1) + "k" : String(n || 0));

/** Strings stay as-is, everything else is pretty JSON. */
export const asText = (v: unknown): string => (typeof v === "string" ? v : JSON.stringify(v, null, 2));
