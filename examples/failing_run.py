"""A run that goes wrong in three classic ways — to try `glowtrace explain` and cost tracking.

    python examples/failing_run.py                       # writes failing_trace.jsonl
    glowtrace explain failing_trace.jsonl                # why did it fail?
    glowtrace cost failing_trace.jsonl --prices examples/prices.json
    glowtrace serve --prices examples/prices.json        # then run again to watch it live

No API key needed: the agents are scripted. What happens:
  1. the SQL tool is called with a table name the agent guessed → error, retried 3× (a loop)
  2. a search tool returns nothing, and the writer answers anyway
  3. one LLM call eats most of the tokens
"""
import os
import time

from glowtrace import Tracer

FAST = os.environ.get("FAST") == "1"
nap = (lambda s: None) if FAST else time.sleep
tr = Tracer(trace_file=os.environ.get("TRACE_FILE", "failing_trace.jsonl"))

REQUEST = "Compare Q3 revenue of our top 3 products with last year and explain the biggest drop."
tr.session("run", "Revenue analyst", input=REQUEST)

with tr.agent("planner", "planner", parent="run", model="gpt-4o-mini",
              system="Break the question into data steps.", input=REQUEST) as a:
    nap(0.4)
    a.output = "1. get Q3 revenue per product (this year + last)\n2. find news on the biggest drop\n3. write answer"
    a.tokens_in, a.tokens_out = 412, 58

try:
    with tr.agent("analyst", "sql_analyst", parent="run", model="gpt-4o",
                  system="Write Snowflake SQL. Tables: sales.orders, sales.products.",
                  input="Get Q3 revenue per product for 2025 and 2026") as a:
        sql = "SELECT product, SUM(amount) FROM sales_2026 WHERE quarter = 3 GROUP BY product"
        for i in range(3):  # the agent keeps retrying the same guess
            try:
                with tr.tool(f"sql{i}", "run_sql", parent="analyst", args={"sql": sql}) as t:
                    nap(0.3)
                    raise RuntimeError("SQL compilation error: Object 'SALES_2026' does not exist or not authorized.")
            except RuntimeError as err:
                last = err
        a.tokens_in, a.tokens_out = 2150, 240
        raise last
except RuntimeError:
    pass

with tr.agent("researcher", "news_researcher", parent="run", model="gpt-4o-mini",
              input="Why did revenue of the top product drop in Q3?") as a:
    with tr.tool("search", "web_search", parent="researcher", args={"q": "top product Q3 revenue drop 2026 internal"}) as t:
        nap(0.5)
        t.result = []
    a.output = "No sources found."
    a.tokens_in, a.tokens_out = 380, 12

with tr.agent("writer", "writer", parent="run", model="gpt-4o",
              system="Write a clear answer for a manager.",
              input="Revenue data: (missing)\nNews: (none)\nWrite the comparison.") as a:
    nap(2.5)
    a.output = "Q3 revenue fell 12% year over year, mainly because Product A dropped after a price change."
    a.tokens_in, a.tokens_out = 9800, 410

tr.update("run", status="error", note="no revenue data", output="Answer written without data (see writer).")
tr.close()
print("wrote", os.environ.get("TRACE_FILE", "failing_trace.jsonl"))
