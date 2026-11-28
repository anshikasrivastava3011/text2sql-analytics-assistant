"""SQL guard: AST-level validation of LLM-generated SQL *before* it touches the DB.

This is defence in depth. The database connection is ALSO read-only (see db.py),
so a bug here cannot cause writes - but the guard gives the LLM precise, fixable
error messages and blocks data exfiltration paths a read-only role would allow
(system catalogs, PII columns, file/network functions, unbounded result sets).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError


class GuardError(Exception):
    """Raised with a message that is safe and useful to show to the LLM and user."""


_SET_OPS = (exp.Select, getattr(exp, "SetOperation", exp.Union))

_FORBIDDEN_NODE_NAMES = (
    "Insert", "Update", "Delete", "Drop", "Create", "Alter", "Command", "Copy",
    "Merge", "Into", "Lock", "Set", "Use", "Pragma", "TruncateTable", "Grant",
    "Transaction", "Commit", "Rollback", "Attach", "Detach", "Analyze",
)
_FORBIDDEN_NODES = tuple(getattr(exp, n) for n in _FORBIDDEN_NODE_NAMES if hasattr(exp, n))

_FORBIDDEN_FUNCS = {
    # time-based DoS / blind exfil
    "pg_sleep", "pg_sleep_for", "pg_sleep_until", "sleep", "randomblob", "benchmark",
    # server file / network / extension access
    "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "pg_stat_file", "lo_import",
    "lo_export", "dblink", "dblink_exec", "load_extension", "readfile", "writefile",
    # session / admin control
    "set_config", "pg_terminate_backend", "pg_cancel_backend", "pg_reload_conf",
    "current_setting", "pg_advisory_lock",
}

_ALLOWED_SCHEMAS = {"public", "main"}


@dataclass
class ValidatedQuery:
    sql: str
    tables: list[str]
    limit_applied: bool


def _clean(sql: str) -> str:
    sql = sql.strip()
    fence = re.match(r"^```(?:sql)?\s*(.*?)\s*```$", sql, re.S | re.I)
    if fence:
        sql = fence.group(1)
    return sql.strip().rstrip(";").strip()


def validate(
    sql: str,
    dialect: str,
    table_columns: dict[str, set[str]],
    blocked_columns: set[str] | None = None,
    max_rows: int = 1000,
) -> ValidatedQuery:
    """Return a safe, LIMIT-bounded version of ``sql`` or raise ``GuardError``.

    table_columns: allow-list of {table: {columns}} the LLM was shown.
    blocked_columns: lower-case column names that must never be read.
    """
    blocked = {c.lower() for c in (blocked_columns or set())}
    allowed_tables = {t.lower() for t in table_columns}
    sql = _clean(sql)
    if not sql:
        raise GuardError("The query is empty.")

    try:
        statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except SqlglotError as e:
        raise GuardError(f"The SQL could not be parsed: {str(e).splitlines()[0]}") from e

    if len(statements) != 1:
        raise GuardError("Exactly one SQL statement is allowed.")
    tree = statements[0]
    if not isinstance(tree, _SET_OPS):
        raise GuardError("Only read-only SELECT queries are allowed.")

    bad = next(tree.find_all(*_FORBIDDEN_NODES), None) if _FORBIDDEN_NODES else None
    if bad is not None:
        raise GuardError(f"Statement type '{type(bad).__name__.upper()}' is not allowed; use SELECT only.")

    for fn in tree.find_all(exp.Func):
        name = (fn.name if isinstance(fn, exp.Anonymous) else fn.sql_name()).lower()
        if name in _FORBIDDEN_FUNCS:
            raise GuardError(f"Function '{name}' is not allowed.")

    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    used_tables: list[str] = []
    for t in tree.find_all(exp.Table):
        name = t.name.lower()
        if not name:  # table-valued function; covered by the function check above
            continue
        if t.db and t.db.lower() not in _ALLOWED_SCHEMAS:
            raise GuardError(f"Schema '{t.db}' is not accessible (system catalogs are blocked).")
        if name in cte_names and not t.db:
            continue
        if name not in allowed_tables:
            raise GuardError(
                f"Table '{t.name}' does not exist. Available tables: {', '.join(sorted(allowed_tables))}."
            )
        if name not in used_tables:
            used_tables.append(name)

    if blocked:
        for col in tree.find_all(exp.Column):
            if col.name.lower() in blocked:
                raise GuardError(f"Column '{col.name}' is restricted (sensitive data) and cannot be queried.")
        for star in tree.find_all(exp.Star):
            if isinstance(star.parent, (exp.Select, exp.Column)):
                hit = [t for t in used_tables if blocked & {c.lower() for c in table_columns.get(t, set())}]
                if hit:
                    raise GuardError(
                        f"SELECT * is not allowed on table(s) with restricted columns ({', '.join(hit)}); "
                        "list the columns explicitly."
                    )

    limit_applied = False
    limit = tree.args.get("limit")
    expr = limit.args.get("expression") if limit else None
    too_big = isinstance(expr, exp.Literal) and expr.is_int and int(expr.name) > max_rows
    if limit is None or not isinstance(expr, exp.Literal) or too_big:
        tree = tree.limit(max_rows)
        limit_applied = True

    return ValidatedQuery(sql=tree.sql(dialect=dialect), tables=used_tables, limit_applied=limit_applied)
