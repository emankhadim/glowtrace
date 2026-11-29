"""Test glowtrace on code it has never seen: LangChain's official multi-agent
supervisor (github.com/langchain-ai/langgraph-supervisor-py), essentially its README quickstart.

The agents below contain no glowtrace code; only the standard OpenTelemetry
setup at the top is added — exactly what a user of glowtrace would do.

    pip install langgraph-supervisor langchain-openai \
        openinference-instrumentation-langchain opentelemetry-exporter-otlp-proto-http
    glowtrace serve                          # terminal 1 → http://localhost:4318
    python examples/test_supervisor.py       # terminal 2

Default LLM is local Ollama (`ollama pull qwen2.5:7b`). For Groq / Gemini / OpenRouter
set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL (see real_agents.py).
"""
import os

# ---------------------------------------------------------------- tracing setup
from openinference.instrumentation.langchain import LangChainInstrumentor
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider = TracerProvider(resource=Resource.create({"service.name": "langgraph-supervisor"}))
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))  # → localhost:4318
trace.set_tracer_provider(provider)
try:
    import glowtrace
    glowtrace.instrument()  # optional: running agents glow while they run
except ImportError:
    pass
LangChainInstrumentor().instrument(tracer_provider=provider)

# ---------------------------------------------------------------- the project under test
from langchain_openai import ChatOpenAI  # noqa: E402
from langgraph.prebuilt import create_react_agent  # noqa: E402
from langgraph_supervisor import create_supervisor  # noqa: E402

model = ChatOpenAI(base_url=os.environ.get("LLM_BASE_URL", "http://localhost:11434/v1"),
                   api_key=os.environ.get("LLM_API_KEY", "ollama"),
                   model=os.environ.get("LLM_MODEL", "qwen2.5:7b"), temperature=0)


def add(a: float, b: float) -> float:
    """Add two numbers."""
    return a + b


def multiply(a: float, b: float) -> float:
    """Multiply two numbers."""
    return a * b


def web_search(query: str) -> str:
    """Search the web for information."""
    return ("Here are the headcounts for each of the FAANG companies in 2024:\n"
            "1. Facebook (Meta): 67,317 employees.\n2. Apple: 164,000 employees.\n"
            "3. Amazon: 1,551,000 employees.\n4. Netflix: 14,000 employees.\n"
            "5. Google (Alphabet): 181,269 employees.")


math_agent = create_react_agent(model=model, tools=[add, multiply], name="math_expert",
                                prompt="You are a math expert. Always use one tool at a time.")
research_agent = create_react_agent(model=model, tools=[web_search], name="research_expert",
                                    prompt="You are a world class researcher with access to web search. Do not do any math.")

workflow = create_supervisor(
    [research_agent, math_agent], model=model,
    prompt="You are a team supervisor managing a research expert and a math expert. "
           "For current events, use research_expert. For math problems, use math_expert.")
app = workflow.compile()

if __name__ == "__main__":
    result = app.invoke({"messages": [{"role": "user",
                                       "content": "what's the combined headcount of the FAANG companies in 2024?"}]})
    print("\n" + result["messages"][-1].content)
    provider.force_flush()
