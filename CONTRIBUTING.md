# Contributing to glowtrace

Thanks for taking a look. Bug reports, traces from frameworks that render oddly, docs fixes and code are all welcome.

## The most useful thing you can send

A trace from a framework that glowtrace shows wrong. Run your app against `glowtrace serve`, click **Copy trace** in the UI, save it as a `.jsonl` file and attach it to a [framework issue](https://github.com/emankhadim/glowtrace/issues/new?template=framework.yml). That's usually enough to write a fix and a test.

If the trace contains prompts or data you can't share, replace the text with placeholders. The span structure and attribute names are what matter.

## Set up

You need Python 3.10+ and, for UI work, Node 22.

```bash
git clone https://github.com/emankhadim/glowtrace
cd glowtrace
python -m venv .venv && source .venv/bin/activate
pip install -e ".[live]" pytest
pytest
```

UI:

```bash
cd web
npm install
npm test
npm run dev      # hot reload; choose "Live" and connect to a running `glowtrace serve`
```

## Where things are

| path | what |
|---|---|
| `glowtrace/otel.py` | OTLP parsing and the span → graph mapper. Most framework fixes go here. |
| `glowtrace/server.py` | HTTP + WebSocket server |
| `glowtrace/tracer.py` | native Python tracer |
| `glowtrace/live.py` | span processor that also sends span starts |
| `web/src/store.ts` | graph state and event handling (no DOM, unit-tested) |
| `web/src/graph.ts`, `layout.ts`, `panel.ts` | rendering |
| `tests/test_mapper.py` | mapper tests, one per convention or bug |

## Making a change

1. Open an issue first for anything bigger than a small fix, so we can agree on the approach.
2. Add a test. For mapper fixes, add a case to `tests/test_mapper.py` built from the spans in the reported trace.
3. If you touched `web/`, run `npm run build` and commit the rebuilt `glowtrace/static/index.html`. CI fails if it is out of date.
4. Keep PRs focused on one thing.

Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/): `feat: …`, `fix: …`, `docs: …`, `test: …`, `ci: …`, `chore: …`.

## Questions

Open a [discussion or issue](https://github.com/emankhadim/glowtrace/issues). There are no silly questions about OpenTelemetry; the span conventions are confusing for everyone.
