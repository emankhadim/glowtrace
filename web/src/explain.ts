import { esc } from "./format";

/** What `GET /api/explain` returns (glowtrace/explain.py → Report). */
export interface Finding {
  severity: "error" | "warning" | "info";
  kind: string;
  node: string;
  title: string;
  path: string;
  what: string;
  hint: string;
  cause: string;
}

export interface Report {
  session: string | null;
  title: string;
  status: string;
  summary: string;
  findings: Finding[];
  duration_s: number | null;
  tokens: number;
  cost: number | null;
  llm: string | null;
}

export type ExplainState =
  | { sid: string; state: "loading"; llm: boolean }
  | { sid: string; state: "done"; report: Report }
  | { sid: string; state: "failed"; error: string };

const ORDER = { error: 0, warning: 1, info: 2 } as const;
const ICON = { error: "✗", warning: "!", info: "·" } as const;

export async function fetchExplain(api: string, sid: string, llm: boolean): Promise<Report> {
  const r = await fetch(`${api}/explain?session=${encodeURIComponent(sid)}${llm ? "&llm=1" : ""}`);
  if (!r.ok) throw new Error(r.status === 401 ? "only clients with the server token may ask the LLM" : `server said ${r.status}`);
  return (await r.json()) as Report;
}

/** The "Why did it fail?" section of the panel. Findings link to their node. */
export function explainView(e: ExplainState | null, sid: string, canAsk: boolean): string {
  if (!canAsk) return "";
  const btn = (label: string, act: string) => `<button class="btn" data-act="${act}">${label}</button>`;
  if (!e || e.sid !== sid) return `<h4>Diagnosis</h4><div>${btn("Explain this run", "explain")}</div>`;
  if (e.state === "loading") return `<h4>Diagnosis</h4><div class="hint">${e.llm ? "Asking the model…" : "Checking the run…"}</div>`;
  if (e.state === "failed") return `<h4>Diagnosis</h4><div class="hint">Could not explain: ${esc(e.error)}</div><div>${btn("Try again", "explain")}</div>`;
  const r = e.report;
  const items = [...r.findings].sort((a, b) => ORDER[a.severity] - ORDER[b.severity]).map((f) => {
    const [first, ...rest] = f.what.split("\n");
    return `<div class="fnd ${f.severity}" data-pin="${esc(f.node)}"><span class="fi-ic">${ICON[f.severity]}</span><div>
      <div>${esc(first)}</div>${rest.map((l) => `<div class="mono sm2">${esc(l.trim())}</div>`).join("")}
      ${f.path && f.path !== f.title ? `<div class="sm2">in ${esc(f.path)}</div>` : ""}
      ${f.hint ? `<div class="fix">→ ${esc(f.hint)}</div>` : ""}</div></div>`;
  }).join("");
  const llm = r.llm
    ? `<h4>In plain words</h4><pre class="llm">${esc(r.llm)}</pre>`
    : `<div>${btn("Explain in plain words (LLM)", "explain-llm")}</div>`;
  return `<h4>Diagnosis</h4><div class="dsum ${esc(r.status)}">${esc(r.summary)}</div>${items}${llm}`;
}
