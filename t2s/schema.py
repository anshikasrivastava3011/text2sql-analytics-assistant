"""Schema introspection, schema linking and prompt-ready rendering."""
from __future__ import annotations

from dataclasses import dataclass, field

import sqlalchemy as sa
from sqlalchemy import inspect, text

from .db import Database
from .semantic import Semantic, tokens

MAX_SAMPLE_VALUES = 6


@dataclass
class Column:
    name: str
    type: str
    pk: bool = False
    fk: str | None = None  # "table.column"
    values: list[str] = field(default_factory=list)  # low-cardinality text values
    value_range: tuple[str, str] | None = None  # for dates
    description: str = ""


@dataclass
class Table:
    name: str
    columns: list[Column]
    rows: int = 0
    description: str = ""


@dataclass
class SchemaInfo:
    tables: dict[str, Table]

    def table_columns(self) -> dict[str, set[str]]:
        """Allow-list used by the guard (blocked columns are removed upstream)."""
        return {t.name.lower(): {c.name.lower() for c in t.columns} for t in self.tables.values()}


def introspect(db: Database, sem: Semantic, sample: bool = True) -> SchemaInfo:
    insp = inspect(db.engine)
    tables: dict[str, Table] = {}
    for tname in sorted(insp.get_table_names()):
        pks = set(insp.get_pk_constraint(tname).get("constrained_columns") or [])
        fks = {}
        for fk in insp.get_foreign_keys(tname):
            for c, rc in zip(fk["constrained_columns"], fk["referred_columns"]):
                fks[c] = f"{fk['referred_table']}.{rc}"
        cols = []
        for c in insp.get_columns(tname):
            if c["name"].lower() in sem.blocked_columns:
                continue  # PII never reaches the prompt
            cols.append(
                Column(
                    name=c["name"],
                    type=str(c["type"]),
                    pk=c["name"] in pks,
                    fk=fks.get(c["name"]),
                    description=sem.column_desc.get((tname.lower(), c["name"].lower()), ""),
                )
            )
            if sample:
                _sample_column(db, tname, cols[-1], c["type"])
        tbl = Table(tname, cols, description=sem.table_desc.get(tname.lower(), ""))
        if sample:
            try:
                with db.engine.connect() as conn:
                    tbl.rows = conn.execute(text(f'SELECT COUNT(*) FROM "{tname}"')).scalar() or 0
            except Exception:  # noqa: BLE001
                tbl.rows = 0
        tables[tname] = tbl
    return SchemaInfo(tables)


def _sample_column(db: Database, table: str, col: Column, sa_type) -> None:
    q = f'"{table}"'
    c = f'"{col.name}"'
    try:
        with db.engine.connect() as conn:
            if isinstance(sa_type, (sa.Date, sa.DateTime)):
                lo, hi = conn.execute(text(f"SELECT MIN({c}), MAX({c}) FROM {q}")).one()
                if lo is not None:
                    col.value_range = (str(lo)[:10], str(hi)[:10])
            elif isinstance(sa_type, sa.String) and not col.pk and not col.fk:
                rows = conn.execute(
                    text(f"SELECT DISTINCT {c} FROM {q} WHERE {c} IS NOT NULL LIMIT {MAX_SAMPLE_VALUES + 1}")
                ).fetchall()
                if 0 < len(rows) <= MAX_SAMPLE_VALUES:
                    col.values = sorted(str(r[0]) for r in rows)
    except Exception:  # noqa: BLE001 - sampling is best-effort
        pass


def link_tables(schema: SchemaInfo, question: str, max_tables: int = 10) -> list[str]:
    """Schema linking: pick the tables most relevant to the question (+ FK neighbours).

    Small schemas are returned whole. For big schemas this keeps the prompt short
    and focused, which measurably improves SQL accuracy and cuts cost.
    """
    names = list(schema.tables)
    if len(names) <= max_tables:
        return names
    q = tokens(question)
    scores: dict[str, float] = {}
    for n, t in schema.tables.items():
        s = 3 * len(q & tokens(n.replace("_", " ")))
        s += sum(len(q & tokens(c.name.replace("_", " "))) for c in t.columns)
        s += len(q & tokens(t.description))
        s += sum(1 for c in t.columns for v in c.values if tokens(v) & q)
        scores[n] = s
    ranked = [n for n, _ in sorted(scores.items(), key=lambda kv: -kv[1]) if scores[n] > 0]
    chosen = ranked[: max(3, max_tables // 2)]
    for n in list(chosen):  # pull in join partners so joins are possible
        for c in schema.tables[n].columns:
            if c.fk:
                ref = c.fk.split(".")[0]
                if ref not in chosen and ref in schema.tables:
                    chosen.append(ref)
    return chosen[:max_tables] or names[:max_tables]


def render(schema: SchemaInfo, table_names: list[str]) -> str:
    lines = []
    for n in table_names:
        t = schema.tables[n]
        head = f"TABLE {t.name} (~{t.rows:,} rows)" if t.rows else f"TABLE {t.name}"
        if t.description:
            head += f"  -- {t.description}"
        lines.append(head)
        for c in t.columns:
            bits = [f"  {c.name} {c.type}"]
            if c.pk:
                bits.append("PRIMARY KEY")
            if c.fk:
                bits.append(f"-> {c.fk}")
            notes = []
            if c.description:
                notes.append(c.description)
            if c.values:
                notes.append("values: " + ", ".join(f"'{v}'" for v in c.values))
            if c.value_range:
                notes.append(f"range {c.value_range[0]}..{c.value_range[1]}")
            if notes:
                bits.append("-- " + "; ".join(notes))
            lines.append(" ".join(bits))
        lines.append("")
    return "\n".join(lines).strip()
