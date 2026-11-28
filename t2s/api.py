"""REST API:  uvicorn t2s.api:app --reload      (docs at http://localhost:8000/docs)

Endpoints
  GET  /health
  GET  /schema                 tables/columns the assistant can see (PII hidden)
  POST /ask                    {question, session_id?} -> sql, rows, chart spec, insight
  DELETE /sessions/{id}        forget a conversation
  POST /feedback               save an approved question+SQL as a few-shot example

Set API_KEY in .env to require an `X-API-Key` header on every call except /health.
"""
from __future__ import annotations

import json
import os
import secrets
from collections import OrderedDict

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from . import audit
from .agent import Assistant
from .config import Settings
from .db import connect
from .llm import AnthropicLLM
from .schema import introspect
from .semantic import Semantic

MAX_SESSIONS = 500


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    session_id: str | None = Field(default=None, description="Reuse to enable follow-up questions")


class AttemptOut(BaseModel):
    sql: str
    stage: str
    error: str | None = None


class AskResponse(BaseModel):
    session_id: str
    ok: bool
    sql: str | None = None
    columns: list[str] = []
    rows: list[dict] = []
    row_count: int = 0
    truncated: bool = False
    summary: str = ""
    assumptions: str = ""
    clarification: str = ""
    error: str = ""
    chart: dict | None = None
    attempts: list[AttemptOut] = []
    elapsed_s: float = 0.0


class FeedbackRequest(BaseModel):
    question: str
    sql: str


def create_app(assistant: Assistant | None = None, api_key: str | None = None) -> FastAPI:
    """App factory; tests inject a pre-built Assistant (with a scripted LLM)."""
    app = FastAPI(title="Ask Your Data API", version="1.0")
    state: dict = {"assistant": assistant, "sessions": OrderedDict()}
    required_key = api_key if api_key is not None else os.getenv("API_KEY", "")

    def get_assistant() -> Assistant:  # built lazily so importing the module needs no DB/key
        if state["assistant"] is None:
            cfg = Settings.from_env()
            db = connect(cfg.database_url, cfg.timeout_s)
            sem = Semantic.load(cfg.semantic_path, cfg.feedback_path)
            state["assistant"] = Assistant(
                db, AnthropicLLM(cfg.api_key, cfg.model), introspect(db, sem), sem, cfg
            )
        return state["assistant"]

    def auth(x_api_key: str | None = Header(default=None)) -> None:
        if required_key and not secrets.compare_digest(x_api_key or "", required_key):
            raise HTTPException(401, "Invalid or missing X-API-Key")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/schema", dependencies=[Depends(auth)])
    def schema(a: Assistant = Depends(get_assistant)) -> dict:
        return {
            "dialect": a.db.dialect,
            "tables": [
                {
                    "name": t.name,
                    "rows": t.rows,
                    "description": t.description,
                    "columns": [{"name": c.name, "type": c.type, "fk": c.fk} for c in t.columns],
                }
                for t in a.schema.tables.values()
            ],
        }

    @app.post("/ask", response_model=AskResponse, dependencies=[Depends(auth)])
    def ask(req: AskRequest, a: Assistant = Depends(get_assistant)) -> AskResponse:
        sid = req.session_id or secrets.token_urlsafe(8)
        sessions: OrderedDict = state["sessions"]
        history = sessions.setdefault(sid, [])
        sessions.move_to_end(sid)
        while len(sessions) > MAX_SESSIONS:
            sessions.popitem(last=False)

        r = a.ask(req.question, history)
        if r.ok:
            history.append((req.question, r.sql))
        out = AskResponse(
            session_id=sid,
            ok=r.ok,
            sql=r.sql,
            truncated=r.truncated,
            summary=r.summary,
            assumptions=r.assumptions,
            clarification=r.clarification,
            error=r.error if not r.ok else "",
            attempts=[AttemptOut(sql=x.sql, stage=x.stage, error=x.error) for x in r.attempts],
            elapsed_s=r.elapsed_s,
        )
        if r.ok:
            out.columns = [str(c) for c in r.df.columns]
            out.rows = json.loads(r.df.to_json(orient="records", date_format="iso"))
            out.row_count = len(r.df)
            out.chart = {"kind": r.chart.kind, "x": r.chart.x, "y": r.chart.y, "color": r.chart.color}
        return out

    @app.delete("/sessions/{session_id}", dependencies=[Depends(auth)])
    def clear_session(session_id: str) -> dict:
        state["sessions"].pop(session_id, None)
        return {"cleared": session_id}

    @app.post("/feedback", dependencies=[Depends(auth)])
    def feedback(req: FeedbackRequest, a: Assistant = Depends(get_assistant)) -> dict:
        audit.save_example(a.cfg.feedback_path, req.question, req.sql)
        return {"saved": True}

    return app


app = create_app()
