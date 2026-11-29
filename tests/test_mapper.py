"""Mapper tests: the three span conventions, out-of-order arrival, plumbing folding."""
from glowtrace.otel import Mapper, Span, parse_json

T = "ab" * 16


def span(sid, parent, name, start, end, **attrs):
    return Span(T, sid, parent, name, start, end, attrs=attrs, resource={"service.name": "test-app"})


def tree(events):
    """Apply events like the UI does; return {id: (parent, kind, title)}."""
    nodes = {}
    for e in events:
        if e["type"] == "node":
            n = nodes.setdefault(e["id"], {})
            n.update({k: e[k] for k in ("parent", "kind", "title", "status", "input", "output", "args", "result", "system", "tokens") if k in e})
        elif e["type"] == "update" and e["id"] in nodes:
            nodes[e["id"]].update({k: v for k, v in e.items() if k not in ("type", "id")})
        elif e["type"] == "remove":
            gone = nodes.pop(e["id"])
            for n in nodes.values():
                if n.get("parent") == e["id"]:
                    n["parent"] = gone.get("parent")
    return nodes


def by_title(nodes, title):
    return next(v | {"id": k} for k, v in nodes.items() if v.get("title") == title)


def test_genai_semconv_agent_tool_chat_out_of_order():
    # exported at span end → children first, root last
    spans = [
        span("c1", "a1", "chat gpt-4o", 1.1, 1.5, **{
            "gen_ai.operation.name": "chat", "gen_ai.request.model": "gpt-4o",
            "gen_ai.usage.input_tokens": 100, "gen_ai.usage.output_tokens": 20,
            "gen_ai.system_instructions": "You are a researcher.",
            "gen_ai.input.messages": '[{"role":"user","parts":[{"type":"text","content":"find X"}]}]',
            "gen_ai.output.messages": '[{"role":"assistant","parts":[{"type":"tool_call","name":"search","arguments":{"q":"X"}}]}]'}),
        span("t1", "a1", "execute_tool search", 1.6, 1.9, **{
            "gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "search",
            "gen_ai.tool.call.arguments": '{"q": "X"}', "gen_ai.tool.call.result": "3 hits"}),
        span("a1", "r", "invoke_agent researcher", 1.0, 2.0, **{
            "gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "researcher"}),
        span("r", "", "workflow", 0.9, 2.1),
    ]
    nodes = tree(Mapper().ingest(spans))
    agent, chat, tool = by_title(nodes, "researcher"), by_title(nodes, "chat · gpt-4o"), by_title(nodes, "search")
    assert agent["kind"] == "agent" and agent["parent"] == "trace-" + T
    assert chat["kind"] == "llm" and chat["parent"] == agent["id"] and chat["tokens"] == 120
    assert chat["system"] == "You are a researcher." and "find X" in chat["input"] and "tool_call search" in chat["output"]
    assert tool["kind"] == "tool" and tool["parent"] == agent["id"] and tool["result"] == "3 hits"
    assert nodes["trace-" + T]["status"] == "done"
    assert not any(v.get("title") == "…" for v in nodes.values())


def test_openllmetry_indexed_prompts():
    s = span("l1", "", "openai.chat", 0, 1, **{
        "traceloop.span.kind": "task", "gen_ai.request.model": "llama3",
        "gen_ai.prompt.0.role": "system", "gen_ai.prompt.0.content": "Be brief.",
        "gen_ai.prompt.1.role": "user", "gen_ai.prompt.1.content": "hi",
        "gen_ai.completion.0.role": "assistant", "gen_ai.completion.0.content": "hello"})
    child = span("l2", "l1", "openai.chat", 0.1, 0.9, **{k: v for k, v in s.attrs.items() if k != "traceloop.span.kind"})
    nodes = tree(Mapper().ingest([child, s]))
    llm = next(v for v in nodes.values() if v.get("kind") == "llm")
    assert llm["system"] == "Be brief." and llm["input"] == "hi" and llm["output"] == "hello"


def test_openinference_plumbing_is_folded_and_generic_agent_promoted():
    oi = "openinference.span.kind"
    spans = [  # LangGraph prebuilt agent shape, exported on end
        span("llm", "seq", "ChatOpenAI", 3, 4, **{oi: "LLM", "llm.model_name": "qwen",
             "llm.input_messages.0.message.role": "user", "llm.input_messages.0.message.content": "q"}),
        span("seq", "ag", "RunnableSequence", 2.9, 4.1, **{oi: "CHAIN"}),
        span("ag", "sub", "agent", 2.8, 4.2, **{oi: "AGENT"}),
        span("tool", "tl", "read_doc", 4.5, 4.6, **{oi: "TOOL", "tool.name": "read_doc", "input.value": "{}"}),
        span("tl", "sub", "tools", 4.4, 4.7, **{oi: "CHAIN"}),
        span("http", "llm", "POST /v1/chat", 3.1, 3.9, **{"http.method": "POST"}),
        span("sub", "node", "researcher", 2.5, 5, **{oi: "CHAIN"}),
        span("node", "root", "research", 2, 5.5, **{oi: "CHAIN"}),
        span("root", "", "LangGraph", 1, 6, **{oi: "CHAIN"}),
    ]
    nodes = tree(Mapper().ingest(spans))
    titles = sorted(v["title"] for v in nodes.values() if v.get("kind") != "session")
    assert titles == ["llm · qwen", "read_doc", "research", "researcher"], titles
    researcher, research = by_title(nodes, "researcher"), by_title(nodes, "research")
    assert researcher["kind"] == "agent" and researcher["parent"] == research["id"]
    assert by_title(nodes, "llm · qwen")["parent"] == researcher["id"]
    assert by_title(nodes, "read_doc")["parent"] == researcher["id"]


def test_live_starts_then_ends_same_result():
    oi = "openinference.span.kind"
    ends = [span("root", "", "LangGraph", 1, 6, **{oi: "CHAIN"}),
            span("node", "root", "research", 2, 5, **{oi: "CHAIN"}),
            span("llm", "node", "ChatOpenAI", 3, 4, **{oi: "LLM", "llm.model_name": "m"})]
    starts = [Span(s.trace_id, s.span_id, s.parent_id, s.name, s.start, None, resource=s.resource) for s in ends]
    m = Mapper()
    events = m.ingest(starts)
    running = tree(events)
    assert by_title(running, "ChatOpenAI")["status"] == "running"  # visible while running
    nodes = tree(events + m.ingest(ends))
    assert by_title(nodes, "llm · m")["parent"] == by_title(nodes, "research")["id"]
    assert nodes["trace-" + T]["status"] == "done"


def test_parse_json_and_error_status():
    doc = {"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "svc"}}]},
           "scopeSpans": [{"spans": [{
               "traceId": T, "spanId": "t1", "parentSpanId": "", "name": "tool",
               "startTimeUnixNano": "1000000000", "endTimeUnixNano": "2000000000",
               "status": {"code": 2, "message": "boom"},
               "attributes": [{"key": "gen_ai.tool.name", "value": {"stringValue": "fetch"}},
                              {"key": "retries", "value": {"intValue": "3"}}]}]}]}]}
    [s] = parse_json(doc)
    assert s.attrs == {"gen_ai.tool.name": "fetch", "retries": 3} and s.status == 2 and s.end == 2.0
    child = Span(T, "c", "t1", "tool", 1.2, 1.5, status=2, status_msg="timeout", attrs={"gen_ai.tool.name": "fetch"})
    nodes = tree(Mapper().ingest([child, s]))
    assert by_title(nodes, "fetch")["status"] == "error"


def test_pass_through_wrappers_are_folded():
    """langgraph-supervisor shape: step X → call_agent → agent X → llm."""
    oi = "openinference.span.kind"
    spans = [
        span("llm", "agentX", "ChatOpenAI", 4, 5, **{oi: "LLM", "llm.model_name": "m"}),
        span("agentX", "call", "research_expert", 3, 6, **{oi: "AGENT"}),
        span("call", "stepX", "call_agent", 2.5, 6.5, **{oi: "AGENT"}),
        span("stepX", "root", "research_expert", 2, 7, **{oi: "CHAIN"}),
        span("root", "", "LangGraph", 1, 8, **{oi: "CHAIN",
             "input.value": '{"messages": [{"type": "human", "data": {"content": "how many?", "type": "human"}}]}'}),
    ]
    nodes = tree(Mapper().ingest(spans))
    titles = sorted(v["title"] for v in nodes.values() if v.get("kind") != "session")
    assert titles == ["llm · m", "research_expert"], titles
    agent = by_title(nodes, "research_expert")
    assert agent["kind"] == "agent" and agent["parent"] == "trace-" + T
    assert nodes["trace-" + T]["input"] == "[human]\nhow many?"


def test_duplicate_span_delivery_is_ignored():
    oi = "openinference.span.kind"
    spans = [span("llm", "a", "ChatOpenAI", 3, 4, **{oi: "LLM", "llm.model_name": "m"}),
             span("a", "w", "x_agent", 2, 5, **{oi: "AGENT"}),
             span("w", "root", "x_agent", 1.5, 5.5, **{oi: "CHAIN"}),
             span("root", "", "G", 1, 6, **{oi: "CHAIN"})]
    m = Mapper()
    events = m.ingest(spans) + m.ingest(spans)  # second exporter delivers everything again
    nodes = tree(events)
    assert sorted(v["title"] for v in nodes.values() if v.get("kind") != "session") == ["llm · m", "x_agent"]
