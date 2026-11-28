# Ask Your Data: AI Text-to-SQL Analytics Assistant

![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-UI-FF4B4B?logo=streamlit&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-REST%20API-009688?logo=fastapi&logoColor=white)
![LLM](https://img.shields.io/badge/LLM-Claude%20API-D97757)
![Tests](https://img.shields.io/badge/tests-49%20passing-brightgreen)
![License](https://img.shields.io/badge/license-MIT-blue)

**Ask a business question in plain English. Get a validated, read-only SQL query, an interactive table, an auto-selected chart, and a plain-English insight.** No SQL knowledge needed.

![Revenue by month: line chart and table](docs/app-chart.png)

> The screenshots in this README were taken in the built-in **offline demo mode** (no API key), which answers the sample questions with stored SQL. With an API key, the assistant answers free-form questions.

## Why this project

Letting an LLM write SQL against a real database is easy to demo and hard to trust. The model can invent columns, write the wrong join, leak sensitive data, or issue a destructive statement. This project focuses on the hard part: **making LLM-generated SQL safe, correct and explainable enough to put in front of non-technical users.**

## How it works

```mermaid
flowchart LR
    Q[Business question] --> L[Schema linking]
    L --> P["Prompt: schema + sample values<br/>+ glossary + few-shot examples"]
    P --> M[LLM]
    M --> G{"SQL guard<br/>(AST check)"}
    G -- rejected --> R[Self-repair loop<br/>error fed back to LLM]
    R --> M
    G -- approved --> X["Execute<br/>READ ONLY transaction<br/>+ timeout + row cap"]
    X -- DB error --> R
    X --> O["Table + chart<br/>+ plain-English insight"]
```

## Features

| Area | What it does |
|---|---|
| **Natural language to SQL** | Turns questions into PostgreSQL (or SQLite) queries with an LLM prompted with the live schema |
| **Schema-aware prompting** | Reads tables, columns, keys and foreign keys, plus sample values for categorical columns and date ranges |
| **Schema linking** | On large databases, sends only the tables relevant to the question and their join partners |
| **Semantic layer** | `semantic_layer.yaml` defines business terms (for example, what counts as *revenue*), column notes and worked examples |
| **Few-shot retrieval** | Picks the most similar worked examples for each question; approved answers can be saved as new examples |
| **Self-repair** | Guard and database errors go back to the model with the exact message, for up to 2 retries |
| **Clarifying questions** | Asks instead of guessing when a question is ambiguous |
| **Follow-ups** | Conversation memory handles questions like "and by channel?" |
| **Charts** | Picks a line, bar, scatter or single-number view automatically; CSV download |
| **Insight** | Writes a short plain-English takeaway from the result rows (can be turned off for privacy) |
| **REST API** | FastAPI service with sessions, optional API-key auth and auto-generated docs |
| **Audit log** | Every question, SQL statement, retry and error is logged to JSONL |
| **Evaluation** | Execution-accuracy benchmark over golden questions, for catching regressions after prompt changes |

## Safety design: defence in depth

Generated SQL is treated as untrusted input. Four independent layers have to agree before any row is returned:

1. **AST guard** (`t2s/guard.py`, built on sqlglot). The query is parsed, not pattern-matched. It allows exactly one `SELECT`; blocks `INSERT/UPDATE/DELETE/DDL/COPY`, `SELECT ... INTO` and `FOR UPDATE`; enforces a table allow-list; blocks system catalogs (`pg_catalog`, `information_schema`); blocks dangerous functions (`pg_sleep`, `pg_read_file`, `set_config`, and others); and forces a `LIMIT`.
2. **PII protection.** Columns listed in `blocked_columns` are hidden from the prompt and rejected by the guard, including through `SELECT *` or `t.*`.
3. **Read-only at the database.** The app connects as a `SELECT`-only PostgreSQL role, inside a `READ ONLY` transaction, with a `statement_timeout`. SQLite runs in `mode=ro` with `query_only`.
4. **Audit trail.** Every attempt is logged, including rejected ones.

Layers 1 and 3 are independent on purpose: a bug in the guard cannot cause a write, and a permissive database role cannot leak PII. `scripts/check_postgres.py` proves it on a live database by trying `DELETE`, `DROP` and `INSERT` as the app's user.

## Screenshots

**Generated SQL and execution trace** (bar chart, table, and the exact SQL that ran):

![SQL and trace panel](docs/app-sql-trace.png)

**REST API** (auto-generated OpenAPI docs):

![FastAPI docs](docs/api-docs.png)

## Quick start

**Requirements:** Python 3.11+. An [Anthropic API key](https://console.anthropic.com) is optional; without one the app runs in demo mode.

```bash
git clone https://github.com/anshikasrivastava3011/text2sql-analytics-assistant.git
cd text2sql-analytics-assistant
pip install -r requirements.txt
cp .env.example .env          # Windows: copy .env.example .env
python scripts/seed.py        # builds the demo e-commerce database
python -m streamlit run app.py
```

The default setup uses SQLite, so nothing else is needed. Add `ANTHROPIC_API_KEY` to `.env` to switch from demo mode to free-form questions.

### Use PostgreSQL

1. Install PostgreSQL and create a database: `createdb -U postgres shop` (or `docker compose up -d`).
2. In `.env`, set:
   ```
   ADMIN_DATABASE_URL=postgresql+psycopg2://postgres:<password>@localhost:5432/shop
   DATABASE_URL=postgresql+psycopg2://analyst_ro:analyst_ro_pw@localhost:5432/shop
   ```
3. Load data and create the read-only role, then verify:
   ```bash
   python scripts/seed.py
   python scripts/check_postgres.py
   ```

### Run the REST API

```bash
uvicorn t2s.api:app --reload      # docs at http://localhost:8000/docs
```

| Endpoint | Purpose |
|---|---|
| `POST /ask` | `{"question": "...", "session_id": "optional"}` returns SQL, rows, chart spec, insight and retry trace |
| `GET /schema` | Tables and columns the assistant can see (PII hidden) |
| `POST /feedback` | Save an approved question and SQL as a few-shot example |
| `DELETE /sessions/{id}` | Forget a conversation |
| `GET /health` | Liveness check |

Set `API_KEY` in `.env` to require an `X-API-Key` header.

## Project structure

```
app.py                  Streamlit UI
t2s/
  agent.py              Orchestration: prompt -> LLM -> guard -> execute -> repair -> insight
  guard.py              AST-based SQL validator
  db.py                 Read-only execution, timeouts, PostgreSQL + SQLite
  schema.py             Introspection, sampling, schema linking, prompt rendering
  semantic.py           Business glossary, descriptions, few-shot retrieval
  llm.py                Claude client (prompt caching), scripted test double, offline demo
  viz.py                Chart selection and Plotly figures
  api.py                FastAPI service
  audit.py              JSONL audit log and saved examples
scripts/
  seed.py               Demo database + read-only role
  check_postgres.py     End-to-end PostgreSQL verification
eval/                   Golden questions and execution-accuracy benchmark
tests/                  49 tests, no API key or network needed
semantic_layer.yaml     Business definitions, PII list, examples
```

## Testing and evaluation

```bash
python -m pytest -q          # 49 tests; the LLM is replaced by a scripted double
python eval/run_eval.py      # real accuracy benchmark (needs ANTHROPIC_API_KEY)
```

The unit tests cover the guard (writes, multi-statement attacks, system catalogs, dangerous functions, PII bypasses), the self-repair loop, read-only enforcement, query timeouts, schema linking, chart selection and the API.

The benchmark scores **execution accuracy**: each golden question's generated SQL and reference SQL are both run, and the result sets must match regardless of row order or column names. Run it after any prompt or semantic-layer change.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | LLM access; empty means offline demo mode |
| `T2S_MODEL` | `claude-sonnet-5-5` | Model used for SQL and insights |
| `DATABASE_URL` | SQLite demo | Database the app queries (use a read-only role) |
| `ADMIN_DATABASE_URL` | SQLite demo | Used only by `seed.py` to create tables and grants |
| `T2S_MAX_ROWS` | 1000 | Hard cap on returned rows |
| `T2S_TIMEOUT_S` | 15 | Query timeout in seconds |
| `T2S_MAX_REPAIRS` | 2 | Self-repair retries |
| `T2S_SUMMARIZE_WITH_DATA` | true | Send up to 20 result rows to the LLM for the insight |
| `API_KEY` | none | Require `X-API-Key` on the REST API |

## Adapting to your own database

1. Point `DATABASE_URL` at a **read-only** role.
2. Edit `semantic_layer.yaml`: define your metrics, list PII columns under `blocked_columns`, and add a few worked examples.
3. Add golden questions to `eval/golden.yaml` and run the benchmark after every change.

## Privacy

The question, the schema (minus blocked columns) and up to 20 result rows are sent to the LLM API. Set `T2S_SUMMARIZE_WITH_DATA=false` to keep result rows inside your network; you then get a row count instead of a written insight.

## Limitations

- Accuracy depends on the model and on how well `semantic_layer.yaml` describes your data.
- Only single `SELECT` queries are supported; there is no write or multi-step workflow.
- The Streamlit UI has no user login. Put it behind your own authentication before sharing it.
- The demo dataset is synthetic.

## License

MIT, see [LICENSE](LICENSE).
