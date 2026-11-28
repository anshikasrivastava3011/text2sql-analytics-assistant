# Ask Your Data — AI Text-to-SQL Analytics Assistant

Ask business questions in plain English; get a validated, read-only SQL query, a table, an
auto-selected chart, and a plain-English insight. Built with Python, SQLAlchemy, PostgreSQL,
Claude (Anthropic API), sqlglot and Streamlit.

## Quick start (zero setup, SQLite)

```powershell
pip install -r requirements.txt
copy .env.example .env        # then put your ANTHROPIC_API_KEY in .env
python scripts/seed.py        # builds data/demo.db (e-commerce: 7k orders, 600 customers)
streamlit run app.py
```

## PostgreSQL

```powershell
docker compose up -d
# in .env: ADMIN_DATABASE_URL=postgresql+psycopg2://postgres:postgres@localhost:5432/shop
#          DATABASE_URL=postgresql+psycopg2://analyst_ro:analyst_ro_pw@localhost:5432/shop
python scripts/seed.py        # creates tables + the SELECT-only role `analyst_ro`
streamlit run app.py
```

## How it works

```
question ─► schema linking ─► prompt (schema + samples + glossary + few-shot) ─► Claude
                                                                                  │
   insight + chart + table ◄─ execute (READ ONLY txn, timeout) ◄─ SQL guard (AST) ◄┘
                                          │ error                    │ rejected
                                          └────── self-repair loop ◄─┘  (up to 2 retries)
```

| Feature | Where |
|---|---|
| Schema introspection with FKs, enum samples, date ranges | `t2s/schema.py` |
| Schema linking for large databases (keeps prompts small) | `link_tables` |
| Semantic layer: metric definitions, column notes, PII list, few-shot examples | `semantic_layer.yaml` |
| AST SQL guard: single SELECT only, table allow-list, no system catalogs, no dangerous functions, PII columns blocked (incl. `SELECT *`), auto `LIMIT` | `t2s/guard.py` |
| Read-only at the database: `analyst_ro` role + `READ ONLY` transaction + `statement_timeout` | `t2s/db.py` |
| Self-repair: SQL errors are fed back to the model with the exact message | `t2s/agent.py` |
| Clarifying questions instead of guessing on ambiguous input | `<clarify>` protocol |
| Multi-turn follow-ups ("and by channel?") | `history` |
| Prompt caching on the schema block (cheaper repeat questions) | `t2s/llm.py` |
| Chart auto-selection (line / bar / scatter / metric) + CSV export | `t2s/viz.py` |
| Audit log of every question, SQL, retry and error | `data/audit.jsonl` |
| 👍 "Save" turns approved answers into few-shot examples | `data/feedback.jsonl` |
| Execution-accuracy benchmark on golden questions | `eval/run_eval.py` |

## REST API (FastAPI)

```powershell
uvicorn t2s.api:app --reload      # interactive docs: http://localhost:8000/docs
```

| Endpoint | Purpose |
|---|---|
| `GET /health` | liveness (always public) |
| `GET /schema` | tables and columns the assistant can see (PII hidden) |
| `POST /ask` | `{"question": "...", "session_id": "optional"}` returns SQL, rows, chart spec, insight, retry trace |
| `DELETE /sessions/{id}` | forget a conversation |
| `POST /feedback` | save an approved question + SQL as a few-shot example |

Reuse the returned `session_id` for follow-up questions. Set `API_KEY` in `.env` to require an
`X-API-Key` header. Failed or rejected queries return HTTP 200 with `ok: false` and the attempt trace.

## Testing

```powershell
python -m pytest -q            # 49 tests, no API key or network needed
python eval/run_eval.py        # real LLM accuracy benchmark (needs API key)
```

## Adapting to your own database

1. Point `DATABASE_URL` at a **read-only** role.
2. Edit `semantic_layer.yaml`: define your metrics, list PII columns in `blocked_columns`, add examples.
3. Add golden questions to `eval/golden.yaml` and run the benchmark after every prompt change.

## Privacy note

The question, schema (minus blocked columns) and up to 20 result rows are sent to the LLM API. Set
`T2S_SUMMARIZE_WITH_DATA=false` to stop result rows leaving your network (you then get a row count
instead of a written insight).
