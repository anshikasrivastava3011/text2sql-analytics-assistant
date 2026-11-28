from dataclasses import replace

from fastapi.testclient import TestClient

from t2s.agent import Assistant
from t2s.api import create_app
from t2s.llm import ScriptedLLM


def client(demo_db, schema, sem, cfg, replies, api_key=""):
    llm = ScriptedLLM(replies)
    cfg = replace(cfg, feedback_path=cfg.audit_path.parent / "fb.jsonl")
    return TestClient(create_app(Assistant(demo_db, llm, schema, sem, cfg), api_key)), llm, cfg


def test_health_and_schema_hide_pii(demo_db, schema, sem, cfg):
    c, _, _ = client(demo_db, schema, sem, cfg, [])
    assert c.get("/health").json() == {"status": "ok"}
    body = c.get("/schema").json()
    cols = [col["name"] for t in body["tables"] for col in t["columns"]]
    assert "orders" in [t["name"] for t in body["tables"]] and "email" not in cols


def test_ask_returns_rows_chart_and_session(demo_db, schema, sem, cfg):
    c, _, _ = client(demo_db, schema, sem, cfg, [
        "<sql>SELECT segment, COUNT(*) AS customers FROM customers GROUP BY segment</sql>", "Summary."])
    r = c.post("/ask", json={"question": "customers per segment"}).json()
    assert r["ok"] and r["row_count"] == 3 and r["columns"] == ["segment", "customers"]
    assert r["chart"]["kind"] == "bar" and r["session_id"] and r["summary"] == "Summary."


def test_followup_reuses_session_history(demo_db, schema, sem, cfg):
    c, llm, _ = client(demo_db, schema, sem, cfg, [
        "<sql>SELECT COUNT(*) AS n FROM orders</sql>", "a",
        "<sql>SELECT COUNT(*) AS n FROM customers</sql>", "b"])
    sid = c.post("/ask", json={"question": "how many orders"}).json()["session_id"]
    c.post("/ask", json={"question": "and customers?", "session_id": sid})
    msgs = llm.calls[2]["messages"]  # call 0 = sql, 1 = summary, 2 = follow-up sql
    assert msgs[0]["content"] == "how many orders" and msgs[-1]["content"] == "and customers?"


def test_failed_query_is_200_with_error_detail(demo_db, schema, sem, cfg):
    c, _, _ = client(demo_db, schema, sem, cfg, ["<sql>DROP TABLE orders</sql>"] * 3)
    r = c.post("/ask", json={"question": "drop everything"})
    assert r.status_code == 200 and not r.json()["ok"] and r.json()["attempts"][0]["stage"] == "guard"


def test_validation_and_auth(demo_db, schema, sem, cfg):
    c, _, _ = client(demo_db, schema, sem, cfg, ["<sql>SELECT 1 AS x FROM orders</sql>", "ok"], api_key="s3cret")
    assert c.post("/ask", json={"question": "hi"}).status_code == 401
    assert c.post("/ask", json={"question": "hi"}, headers={"X-API-Key": "s3cret"}).status_code == 422  # too short
    assert c.get("/health").status_code == 200  # health is public
    ok = c.post("/ask", json={"question": "count rows"}, headers={"X-API-Key": "s3cret"})
    assert ok.status_code == 200


def test_feedback_saved(demo_db, schema, sem, cfg):
    c, _, cfg2 = client(demo_db, schema, sem, cfg, [])
    assert c.post("/feedback", json={"question": "q", "sql": "SELECT 1"}).json() == {"saved": True}
    assert "SELECT 1" in cfg2.feedback_path.read_text()
