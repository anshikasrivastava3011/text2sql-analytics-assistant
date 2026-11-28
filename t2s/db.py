"""Read-only database access (PostgreSQL in production, SQLite for the zero-setup demo)."""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import make_url


class QueryError(Exception):
    """Database rejected or failed the query (message is fed back to the LLM)."""


@dataclass
class Database:
    engine: Engine
    timeout_s: int

    @property
    def dialect(self) -> str:
        """sqlglot dialect name."""
        return "postgres" if self.engine.dialect.name == "postgresql" else self.engine.dialect.name

    def run(self, sql: str) -> pd.DataFrame:
        """Execute ``sql`` in a READ ONLY transaction with a statement timeout."""
        try:
            with self.engine.connect() as conn:
                if self.engine.dialect.name == "postgresql":
                    conn.execute(text("SET TRANSACTION READ ONLY"))
                    conn.execute(text(f"SET LOCAL statement_timeout = {int(self.timeout_s * 1000)}"))
                    return pd.read_sql(text(sql), conn)
                # SQLite: no statement_timeout, so abort via the progress handler.
                raw = conn.connection.driver_connection
                deadline = time.monotonic() + self.timeout_s
                raw.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
                try:
                    return pd.read_sql(text(sql), conn)
                finally:
                    raw.set_progress_handler(None, 0)
        except Exception as e:  # noqa: BLE001 - normalise driver-specific errors
            msg = str(getattr(e, "orig", e)).strip().splitlines()[0]
            if "interrupted" in msg.lower() or "statement timeout" in msg.lower():
                msg = f"Query exceeded the {self.timeout_s}s time limit; make it more selective."
            raise QueryError(msg) from e


def connect(url: str, timeout_s: int = 15) -> Database:
    u = make_url(url)
    if u.get_backend_name() == "sqlite":
        path = Path(u.database or "").resolve()
        if not path.exists():
            raise FileNotFoundError(f"{path} not found - run `python scripts/seed.py` first.")

        def _open() -> sqlite3.Connection:
            c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, check_same_thread=False)
            c.execute("PRAGMA query_only = ON")
            return c

        engine = create_engine("sqlite://", creator=_open)
    else:
        engine = create_engine(
            url,
            pool_pre_ping=True,
            connect_args={"options": "-c default_transaction_read_only=on"}
            if u.get_backend_name() == "postgresql"
            else {},
        )
    return Database(engine=engine, timeout_s=timeout_s)
