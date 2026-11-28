import json

import pytest

from t2s.agent import Assistant
from t2s.db import QueryError
from t2s.llm import ScriptedLLM
from t2s.schema import link_tables, render
from t2s.viz import suggest_chart


def make(demo_db, schema, sem, cfg, replies):
    llm = ScriptedLLM(replies)
    return Assistant(demo_db, llm, schema, sem, cfg), llm


def test_happy_path(demo_db, schema, sem, cfg):
    a, _ = make(demo_db, schema, sem, cfg, [
        "<sql>SELECT segment, COUNT(*) AS customers FROM customers GROUP BY segment</sql>",
        "Most customers are consumers.",
    ])
    r = a.ask("How many customers per segment?")
    assert r.ok and len(r.df) == 3 and r.summary == "Most customers are consumers."
    assert r.chart.kind == "bar" and r.chart.x == "segment"
    assert len(r.attempts) == 1


def test_self_repair_after_database_error(demo_db, schema, sem, cfg):
    # Guard passes (table exists) but the column is wrong -> DB error -> LLM fixes it.
    a, llm = make(demo_db, schema, sem, cfg, [
        "<sql>SELECT nme FROM customers</sql>",
        "<sql>SELECT name FROM customers LIMIT 3</sql>",
        "Three names.",
    ])
    r = a.ask("list customer names")
    assert r.ok and len(r.attempts) == 2
    assert r.attempts[0].stage == "database" and "nme" in r.attempts[0].error
    assert "failed (database)" in llm.calls[1]["messages"][-1]["content"]


def test_guard_rejection_triggers_repair(demo_db, schema, sem, cfg):
    a, _ = make(demo_db, schema, sem, cfg, [
        "<sql>DELETE FROM orders</sql>",
        "<sql>SELECT COUNT(*) AS n FROM orders</sql>",
        "Seven thousand.",
    ])
    r = a.ask("how many orders")
    assert r.ok and r.attempts[0].stage == "guard"
    assert r.chart.kind == "metric"


def test_pii_never_returned_even_if_model_tries(demo_db, schema, sem, cfg):
    a, _ = make(demo_db, schema, sem, cfg, ["<sql>SELECT email FROM customers</sql>"] * 3)
    r = a.ask("give me emails")
    assert not r.ok and "restricted" in r.error
    assert all(at.stage == "guard" for at in r.attempts)


def test_gives_up_after_max_repairs(demo_db, schema, sem, cfg):
    a, _ = make(demo_db, schema, sem, cfg, ["<sql>SELECT x FROM customers</sql>"] * 3)
    r = a.ask("bad")
    assert not r.ok and len(r.attempts) == 3


def test_clarification_short_circuits(demo_db, schema, sem, cfg):
    a, llm = make(demo_db, schema, sem, cfg, ["<clarify>Which time period do you mean?</clarify>"])
    r = a.ask("how are we doing?")
    assert r.clarification and not r.ok and len(llm.calls) == 1


def test_followup_gets_history(demo_db, schema, sem, cfg):
    a, llm = make(demo_db, schema, sem, cfg, ["<sql>SELECT 1 AS x FROM orders</sql>", "ok"])
    a.ask("and by channel?", history=[("revenue by month", "SELECT 1")])
    msgs = llm.calls[0]["messages"]
    assert msgs[0]["content"] == "revenue by month" and msgs[-1]["content"] == "and by channel?"


def test_audit_log_written(demo_db, schema, sem, cfg):
    a, _ = make(demo_db, schema, sem, cfg, ["<sql>SELECT COUNT(*) AS n FROM orders</sql>", "x"])
    a.ask("count")
    rec = json.loads(cfg.audit_path.read_text().splitlines()[0])
    assert rec["ok"] and rec["rows"] == 1


def test_database_is_physically_read_only(demo_db):
    # Bypass the guard entirely: the connection itself must refuse writes.
    with pytest.raises(QueryError):
        demo_db.run("DELETE FROM orders")
    with pytest.raises(QueryError):
        demo_db.run("DROP TABLE orders")


def test_timeout_aborts_runaway_query(demo_db):
    from dataclasses import replace

    fast = replace(demo_db, timeout_s=1)
    with pytest.raises(QueryError, match="time limit"):
        fast.run(
            "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c WHERE x < 500000000) SELECT COUNT(*) FROM c"
        )


def test_schema_hides_pii_and_shows_samples(schema):
    text = render(schema, list(schema.tables))
    assert "email" not in text.lower()
    assert "'completed'" in text and "range 20" in text
    assert "-> customers.id" in text


def test_prompt_contains_glossary_and_examples(demo_db, schema, sem, cfg):
    a, _ = make(demo_db, schema, sem, cfg, [])
    system = a._system("What is our revenue by month?")[0]
    assert "GLOSSARY" in system and "order_items.quantity" in system
    assert "strftime" in system  # sqlite-specific few-shot picked
    assert "TODAY: 2026-10-31" in system


def test_schema_linking_on_large_schema(schema):
    # Duplicate tables to simulate a big warehouse; linking should narrow the set.
    from t2s.schema import SchemaInfo, Table

    big = dict(schema.tables)
    for i in range(30):
        big[f"noise_{i}"] = Table(f"noise_{i}", [], description="unrelated")
    picked = link_tables(SchemaInfo(big), "returns by product", max_tables=8)
    assert "returns" in picked and "products" in picked and len(picked) <= 8


def test_chart_suggestions():
    import pandas as pd

    assert suggest_chart(pd.DataFrame({"month": ["2026-01-01", "2026-02-01"], "rev": [1.0, 2.0]})).kind == "line"
    assert suggest_chart(pd.DataFrame({"cat": ["a", "b"], "n": [1, 2]})).kind == "bar"
    assert suggest_chart(pd.DataFrame({"n": [5]})).kind == "metric"
    assert suggest_chart(pd.DataFrame({"a": ["x"], "b": ["y"]})).kind == "table"
