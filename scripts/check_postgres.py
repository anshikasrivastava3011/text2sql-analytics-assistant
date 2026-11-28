"""Verify the PostgreSQL setup end to end.   python scripts/check_postgres.py

Checks: .env URLs -> server reachable -> data seeded -> read-only user works ->
writes are refused -> the app's schema reader and SQL guard work on Postgres.
Each failure prints the likely fix.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import sqlalchemy as sa  # noqa: E402

from t2s.config import Settings  # noqa: E402
from t2s.db import QueryError, connect  # noqa: E402
from t2s.guard import GuardError, validate  # noqa: E402
from t2s.schema import introspect  # noqa: E402
from t2s.semantic import Semantic  # noqa: E402

failed = 0


def step(name: str, ok: bool, detail: str = "", fix: str = "") -> bool:
    global failed
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))
    if not ok:
        failed += 1
        if fix:
            print(f"       fix: {fix}")
    return ok


def explain(e: Exception) -> str:
    msg = str(getattr(e, "orig", e)).strip().splitlines()[0]
    hints = {
        "password authentication failed": "wrong password in .env (use a simple password without @ # / symbols).",
        "Connection refused": "Postgres is not running: Services -> postgresql-x64-16 -> Start.",
        "could not connect": "Postgres is not running or the port is not 5432.",
        "does not exist": "create the database first:  createdb -U postgres shop",
    }
    for k, v in hints.items():
        if k.lower() in msg.lower():
            return f"{msg}\n       fix: {v}"
    return msg


def main() -> int:
    import os

    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    cfg = Settings.from_env()
    admin = os.getenv("ADMIN_DATABASE_URL", "")

    if not step("DATABASE_URL is PostgreSQL", cfg.database_url.startswith("postgresql"),
                cfg.database_url.split("@")[-1] if "@" in cfg.database_url else cfg.database_url,
                "in .env set DATABASE_URL=postgresql+psycopg2://analyst_ro:analyst_ro_pw@localhost:5432/shop"):
        return 1
    step("ADMIN_DATABASE_URL is PostgreSQL", admin.startswith("postgresql"), "",
         "in .env set ADMIN_DATABASE_URL=postgresql+psycopg2://postgres:YOURPASSWORD@localhost:5432/shop")

    if admin.startswith("postgresql"):
        try:
            with sa.create_engine(admin).connect() as c:
                ver = c.execute(sa.text("SHOW server_version")).scalar()
            step("Admin login works", True, f"PostgreSQL {ver}")
        except Exception as e:  # noqa: BLE001
            step("Admin login works", False, explain(e))
            return 1

    try:
        db = connect(cfg.database_url, cfg.timeout_s)
        n = db.run("SELECT COUNT(*) AS n FROM orders").iloc[0, 0]
        step("Read-only user can read data", n > 0, f"{n:,} orders",
             "run: python scripts/seed.py (creates the tables and the analyst_ro user)")
    except Exception as e:  # noqa: BLE001
        step("Read-only user can read data", False, explain(e),
             "run: python scripts/seed.py (creates the tables and the analyst_ro user)")
        return 1

    for label, stmt in [("DELETE", "DELETE FROM orders"), ("DROP", "DROP TABLE orders"),
                        ("INSERT", "INSERT INTO categories (id, name) VALUES (999, 'x')")]:
        try:
            db.run(stmt)
            step(f"{label} is refused by the database", False, "the write SUCCEEDED - check the role grants")
        except QueryError as e:
            step(f"{label} is refused by the database", True, str(e)[:70])

    try:
        sem = Semantic.load(cfg.semantic_path)
        schema = introspect(db, sem)
        step("Schema reader works", len(schema.tables) >= 6, f"{len(schema.tables)} tables, dialect={db.dialect}")
        v = validate("SELECT segment, COUNT(*) FROM customers GROUP BY segment", db.dialect,
                     schema.table_columns(), sem.blocked_columns, cfg.max_rows)
        df = db.run(v.sql)
        step("Guard + query run on Postgres", len(df) == 3, f"{len(df)} segments")
        try:
            validate("SELECT email FROM customers", db.dialect, schema.table_columns(), sem.blocked_columns)
            step("PII column blocked", False)
        except GuardError:
            step("PII column blocked", True)
    except Exception as e:  # noqa: BLE001
        step("App layer on Postgres", False, explain(e))

    print("\nAll checks passed. Run: streamlit run app.py" if not failed else f"\n{failed} check(s) failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
