"""Orchestrates: schema linking -> prompt -> LLM -> guard -> execute -> self-repair -> insight."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from . import audit
from .config import Settings
from .db import Database, QueryError
from .guard import GuardError, validate
from .llm import LLM
from .schema import SchemaInfo, link_tables, render
from .semantic import Semantic
from .viz import ChartSpec, suggest_chart

_SQL = re.compile(r"<sql>(.*?)</sql>", re.S | re.I)
_FENCE = re.compile(r"```(?:sql)?\s*(.*?)```", re.S | re.I)
_CLARIFY = re.compile(r"<clarify>(.*?)</clarify>", re.S | re.I)
_ASSUME = re.compile(r"<assumptions>(.*?)</assumptions>", re.S | re.I)

_DIALECT_HINTS = {
    "postgres": "PostgreSQL 16. Use DATE_TRUNC, EXTRACT, ::type casts, ILIKE, and COALESCE. Round with ROUND(x::numeric, 2).",
    "sqlite": "SQLite 3. Use strftime() for date parts, no DATE_TRUNC/ILIKE/EXTRACT. Dates are ISO text 'YYYY-MM-DD'.",
}

SYSTEM_RULES = """You are a senior data analyst who answers business questions by writing ONE SQL query.

RULES
- Output a single read-only SELECT (CTEs allowed). Never write INSERT/UPDATE/DELETE/DDL.
- Use ONLY the tables and columns in the schema below. Never invent columns. Qualify columns with table aliases.
- Follow the business definitions in the glossary exactly (e.g. what counts as revenue).
- Give every output column a clear, human-readable alias. Order results sensibly.
- Resolve relative dates ("last month", "this year") from TODAY below, not from your own clock.
- If the question is genuinely ambiguous or cannot be answered from this schema, do NOT guess:
  reply only with <clarify>one short question or explanation</clarify>.
- Otherwise reply with:
  <assumptions>one short line, only if you made a non-obvious assumption</assumptions>
  <sql>
  SELECT ...
  </sql>"""


@dataclass
class Attempt:
    sql: str
    stage: str  # "guard" | "database" | "ok"
    error: str | None = None


@dataclass
class Result:
    question: str
    sql: str | None = None
    df: pd.DataFrame | None = None
    summary: str = ""
    assumptions: str = ""
    clarification: str = ""
    error: str = ""
    chart: ChartSpec = field(default_factory=lambda: ChartSpec("table"))
    attempts: list[Attempt] = field(default_factory=list)
    truncated: bool = False
    elapsed_s: float = 0.0

    @property
    def ok(self) -> bool:
        return self.df is not None


def _extract(reply: str) -> tuple[str | None, str, str]:
    """-> (sql, clarification, assumptions)"""
    clar = _CLARIFY.search(reply)
    assume = _ASSUME.search(reply)
    m = _SQL.search(reply) or _FENCE.search(reply)
    sql = m.group(1).strip() if m else None
    return sql, (clar.group(1).strip() if clar else ""), (assume.group(1).strip() if assume else "")


class Assistant:
    def __init__(self, db: Database, llm: LLM, schema: SchemaInfo, sem: Semantic, cfg: Settings):
        self.db, self.llm, self.schema, self.sem, self.cfg = db, llm, schema, sem, cfg

    # -- prompt -----------------------------------------------------------------
    def _system(self, question: str) -> list[str]:
        tables = link_tables(self.schema, question)
        today = self.sem.as_of_date or date.today().isoformat()
        parts = [
            f"{SYSTEM_RULES}\n\nDIALECT: {_DIALECT_HINTS.get(self.db.dialect, self.db.dialect)}\nTODAY: {today}",
            "SCHEMA\n" + render(self.schema, tables),
        ]
        gloss = self.sem.relevant_glossary(question)
        if gloss:
            parts.append("GLOSSARY\n" + "\n".join(f"- {k}: {v}" for k, v in gloss.items()))
        exs = self.sem.pick_examples(question, self.db.dialect)
        if exs:
            parts.append(
                "EXAMPLES\n"
                + "\n\n".join(f"Q: {e.question}\n<sql>\n{e.sql}\n</sql>" for e in exs)
            )
        # Stable prefix first so the API can cache it; question-specific parts after.
        return ["\n\n".join(parts)]

    # -- main entry ---------------------------------------------------------------
    def ask(self, question: str, history: list[tuple[str, str]] | None = None) -> Result:
        """history: prior (question, executed_sql) pairs for follow-up questions."""
        t0 = time.monotonic()
        res = Result(question=question)
        system = self._system(question)
        msgs: list[dict] = []
        for q, s in (history or [])[-4:]:
            msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": f"<sql>\n{s}\n</sql>"}]
        msgs.append({"role": "user", "content": question})

        for attempt_no in range(self.cfg.max_repairs + 1):
            reply = self.llm.complete(system, msgs)
            sql, clar, assume = _extract(reply)
            if clar and not sql:
                res.clarification = clar
                break
            if not sql:
                res.error = "The model did not return a SQL query."
                break
            res.assumptions = assume or res.assumptions

            err_stage, err = "ok", None
            try:
                vq = validate(
                    sql,
                    self.db.dialect,
                    self.schema.table_columns(),
                    self.sem.blocked_columns,
                    self.cfg.max_rows,
                )
                df = self.db.run(vq.sql)
                res.sql, res.df = vq.sql, df
                res.truncated = len(df) >= self.cfg.max_rows
                res.attempts.append(Attempt(vq.sql, "ok"))
                break
            except GuardError as e:
                err_stage, err = "guard", str(e)
            except QueryError as e:
                err_stage, err = "database", str(e)

            res.attempts.append(Attempt(sql, err_stage, err))
            res.error = err or ""
            # Self-repair: show the model its own SQL and the precise error.
            msgs += [
                {"role": "assistant", "content": reply},
                {
                    "role": "user",
                    "content": f"That query failed ({err_stage}): {err}\n"
                    "Fix it and reply again in the same format.",
                },
            ]

        if res.ok:
            res.error = ""
            res.chart = suggest_chart(res.df)
            res.summary = self._summarize(res)
        res.elapsed_s = round(time.monotonic() - t0, 2)
        audit.log(
            self.cfg.audit_path,
            {
                "question": question,
                "ok": res.ok,
                "sql": res.sql,
                "rows": None if res.df is None else len(res.df),
                "attempts": [(a.stage, a.error) for a in res.attempts],
                "clarification": res.clarification,
                "error": res.error,
                "elapsed_s": res.elapsed_s,
            },
        )
        return res

    def _summarize(self, res: Result) -> str:
        if res.df is None or res.df.empty:
            return "The query ran but returned no rows."
        if not self.cfg.summarize_with_data:
            return f"Returned {len(res.df):,} row(s)."
        try:
            sample = res.df.head(20).to_csv(index=False)
            note = f" (showing the first 20 of {len(res.df):,} rows)" if len(res.df) > 20 else ""
            if res.truncated:
                note += f" (results were capped at {self.cfg.max_rows:,} rows)"
            return self.llm.complete(
                ["You explain query results to non-technical business users in 2-3 plain sentences. "
                 "State only facts visible in the data. Lead with the key takeaway. No SQL jargon."],
                [{"role": "user", "content": f"Question: {res.question}\n\nResult{note}:\n{sample}"}],
                max_tokens=300,
            ).strip()
        except Exception:  # noqa: BLE001 - insight is optional; never fail the query
            return f"Returned {len(res.df):,} row(s)."
