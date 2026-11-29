"""A LangGraph agent team, visualised by glowtrace with zero glowtrace-specific code
in the agents themselves — just standard OpenTelemetry + OpenInference.

    pip install glowtrace[live] langgraph langchain-openai \
        openinference-instrumentation-langchain opentelemetry-exporter-otlp-proto-http
    glowtrace serve                       # terminal 1 → http://localhost:4318
    python examples/langgraph_team.py     # terminal 2

LLM: any OpenAI-compatible endpoint (defaults to local Ollama; see real_agents.py for Groq/Gemini/OpenRouter).
"""
import os
import sys
from typing import TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import create_react_agent
from openinference.instrumentation.langchain import LangChainInstrumentor
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

import tools as T

# ---- standard OpenTelemetry setup (this is what you'd already have) ------------
provider = TracerProvider(resource=Resource.create({"service.name": "langgraph-team"}))
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))  # → localhost:4318 by default
trace.set_tracer_provider(provider)

# ---- the only glowtrace line: also stream span *starts* so running agents glow --
if os.environ.get("GLOWTRACE_LIVE", "1") == "1":
    import glowtrace
    glowtrace.instrument()

LangChainInstrumentor().instrument(tracer_provider=provider)

# ---- the agents ----------------------------------------------------------------
llm = ChatOpenAI(base_url=os.environ.get("LLM_BASE_URL", "http://localhost:11434/v1"),
                 api_key=os.environ.get("LLM_API_KEY", "ollama"),
                 model=os.environ.get("LLM_MODEL", "qwen2.5:7b"), temperature=0.2)

list_docs, read_doc, calculator = tool(T.list_docs), tool(T.read_doc), tool(T.calculator)

researcher = create_react_agent(
    llm, [list_docs, read_doc], name="researcher",
    prompt="You collect facts from company documents. Use list_docs then read_doc. "
           "Return only the facts and numbers relevant to the question, with the doc name.")
analyst = create_react_agent(
    llm, [calculator], name="analyst",
    prompt="You are a careful analyst. Use the calculator for EVERY arithmetic step. "
           "Return the numbers and the formula you used.")


class State(TypedDict):
    question: str
    facts: str
    analysis: str
    answer: str


def research(state: State):
    out = researcher.invoke({"messages": [HumanMessage(state["question"])]})
    return {"facts": out["messages"][-1].content}


def analyse(state: State):
    msg = f"Question: {state['question']}\nFacts:\n{state['facts']}"
    out = analyst.invoke({"messages": [HumanMessage(msg)]})
    return {"analysis": out["messages"][-1].content}


def write(state: State):
    out = llm.invoke([SystemMessage("Write a crisp answer for a manager: 3–5 sentences, key numbers, one caveat."),
                      HumanMessage(f"Question: {state['question']}\nFacts:\n{state['facts']}\n"
                                   f"Analysis:\n{state['analysis']}")])
    return {"answer": out.content}


g = StateGraph(State)
g.add_node("research", research)
g.add_node("analyse", analyse)
g.add_node("write", write)
g.add_edge(START, "research")
g.add_edge("research", "analyse")
g.add_edge("analyse", "write")
g.add_edge("write", END)
app = g.compile()

if __name__ == "__main__":
    q = sys.argv[1] if len(sys.argv) > 1 else (
        "Which Nordlicht product line is growing fastest, and what Q4 2026 revenue should we expect "
        "from it if the Q2→Q3 growth rate continues?")
    result = app.invoke({"question": q})
    print("\n" + result["answer"])
    provider.force_flush()
