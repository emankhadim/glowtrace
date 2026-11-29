"""A fake 3-agent run that streams to Glowtrace — no API key needed.

    python relay.py           # terminal 1
    open index.html → mode "Live (WebSocket)" → Connect
    python example_run.py     # terminal 2
"""
import random
import time

from glowtrace import Tracer

tr = Tracer(trace_file="example_trace.jsonl")
nap = lambda a=0.6, b=1.6: time.sleep(random.uniform(a, b))

REQUEST = "Summarise this week's top 3 AI papers on agent evaluation."
tr.session("orch", "Orchestrator", input=REQUEST, model="claude-sonnet",
           system="Delegate to specialists. Finish when the editor approves.")
for sid, title in [("s1", "Search"), ("s2", "Read papers"), ("s3", "Write summary")]:
    tr.plan_step(sid, title, parent="orch")
nap()

with tr.step("s1", "Search", parent="orch"):
    task = "Find this week's papers on agent evaluation. Return 3 arXiv ids."
    with tr.agent("search", "searcher", parent="s1", model="claude-haiku",
                  system="You find papers. Return ids only.", input=task) as a:
        tr.message("orch", "search", task)
        nap()
        with tr.tool("t1", "arxiv_search", parent="search", args={"q": "agent evaluation", "days": 7}) as t:
            tr.message("search", "t1", "arxiv_search(q='agent evaluation', days=7)")
            nap(1, 2)
            t.result = "14 hits"
            tr.message("t1", "search", "14 hits")
        a.output, a.tokens = "2611.01234, 2611.04567, 2611.07890", 920
        tr.message("search", "orch", a.output)

with tr.step("s2", "Read papers", parent="orch"):
    for i, pid in enumerate(["2611.01234", "2611.04567", "2611.07890"]):
        with tr.agent(f"r{i}", f"reader-{i+1}", parent="s2", model="claude-haiku",
                      system="Extract claim, method, result.", input=f"Read arXiv:{pid}") as a:
            tr.message("orch", f"r{i}", f"Read arXiv:{pid}")
            nap(1, 2.2)
            a.output, a.tokens = f"{pid}: key claim … method … result …", random.randint(2000, 5000)
            tr.message(f"r{i}", "orch", a.output)

with tr.step("s3", "Write summary", parent="orch"):
    with tr.agent("writer", "writer", parent="s3", model="claude-sonnet",
                  system="Write a crisp 5-bullet digest.", input="Combine the 3 reader notes.") as a:
        tr.message("orch", "writer", "Combine the 3 reader notes into a 5-bullet digest.")
        nap(1.5, 2.5)
        a.output, a.tokens = "• … • … • … • … • …", 1800
        tr.message("writer", "orch", "Digest ready.")

tr.end_session("orch", output="Digest delivered.")
tr.close()
print("done — trace saved to example_trace.jsonl")
