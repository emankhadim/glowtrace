"""A real multi-agent run on any OpenAI-compatible LLM, streamed to Glowtrace.

Pick a provider (all have a free option):

  Ollama (local, free)   LLM_BASE_URL=http://localhost:11434/v1  LLM_MODEL=qwen2.5:7b      LLM_API_KEY=ollama
  Groq (free tier)       LLM_BASE_URL=https://api.groq.com/openai/v1  LLM_MODEL=llama-3.3-70b-versatile
  OpenRouter (:free)     LLM_BASE_URL=https://openrouter.ai/api/v1  LLM_MODEL=<any model ending in :free>
  Gemini (free tier)     LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/  LLM_MODEL=gemini-2.0-flash

Then:
  glowtrace serve                       # terminal 1 → open http://localhost:4318
  python examples/real_agents.py        # terminal 2
  python examples/real_agents.py "your own question about the docs"
"""
import os
import sys

from openai import OpenAI

from glowtrace import Tracer
from agent_loop import Agent  # noqa: E402  (examples/agent_loop.py)

QUESTION = sys.argv[1] if len(sys.argv) > 1 else (
    "Which Nordlicht product line is growing fastest, and what Q4 2026 revenue should we expect "
    "from it if the Q2→Q3 growth rate continues? Show the calculation.")

client = OpenAI(base_url=os.environ.get("LLM_BASE_URL", "http://localhost:11434/v1"),
                api_key=os.environ.get("LLM_API_KEY", "ollama"))
MODEL = os.environ.get("LLM_MODEL", "qwen2.5:7b")
FAST_MODEL = os.environ.get("LLM_FAST_MODEL", MODEL)


from tools import calculator, list_docs, read_doc  # noqa: E402


# ---------- the team ----------
tr = Tracer(trace_file="last_run.jsonl")
planner = Agent(tr, client, model=FAST_MODEL, name="planner",
                system="You plan research. Reply with a short numbered plan (max 4 lines). No tools.")
researcher = Agent(tr, client, model=FAST_MODEL, name="researcher", tools=[list_docs, read_doc],
                   system="You collect facts from company documents. Use list_docs then read_doc. "
                          "Return only the facts and numbers relevant to the question, with the doc name.")
analyst = Agent(tr, client, model=MODEL, name="analyst", tools=[calculator],
                system="You are a careful analyst. Use the calculator for EVERY arithmetic step. "
                       "Return the numbers and the formula you used.")
writer = Agent(tr, client, model=MODEL, name="writer",
               system="Write a crisp answer for a manager: 3–5 sentences, include the key numbers and one caveat.")
critic = Agent(tr, client, model=MODEL, name="critic",
               system="Check the answer against the facts and calculation. Reply 'APPROVE' if correct, "
                      "otherwise list the specific problems.")

tr.session("orch", "Orchestrator", model=MODEL, input=QUESTION,
           system="Delegate: plan → research → analyse → write → review (one revision max).")
for sid, title in [("plan", "Plan"), ("research", "Gather facts"), ("analyse", "Analyse"),
                   ("write", "Write answer"), ("review", "Review")]:
    tr.plan_step(sid, title, parent="orch")

with tr.step("plan", "Plan", parent="orch"):
    plan = planner.run(f"Question: {QUESTION}", parent="plan", sender="orch")

with tr.step("research", "Gather facts", parent="orch"):
    facts = researcher.run(f"Question: {QUESTION}\nPlan:\n{plan}", parent="research", sender="orch")

with tr.step("analyse", "Analyse", parent="orch"):
    numbers = analyst.run(f"Question: {QUESTION}\nFacts:\n{facts}", parent="analyse", sender="orch")

with tr.step("write", "Write answer", parent="orch"):
    draft = writer.run(f"Question: {QUESTION}\nFacts:\n{facts}\nAnalysis:\n{numbers}", parent="write", sender="orch")

with tr.step("review", "Review", parent="orch"):
    verdict = critic.run(f"Facts:\n{facts}\nAnalysis:\n{numbers}\nAnswer:\n{draft}", parent="review", sender="orch")
    if "APPROVE" not in verdict.upper():
        draft = writer.run(f"Revise this answer.\nAnswer:\n{draft}\nProblems:\n{verdict}\nFacts:\n{facts}\n"
                           f"Analysis:\n{numbers}", parent="review", sender="critic", title="writer · revision")

tr.end_session("orch", output=draft)
tr.close()
print("\n" + draft)
