"""Streamlit UI:  streamlit run app.py"""
from __future__ import annotations

import streamlit as st

from t2s import audit
from t2s.agent import Assistant, Result
from t2s.config import Settings
from t2s.db import connect
import yaml

from t2s.config import ROOT
from t2s.llm import AnthropicLLM, DemoLLM
from t2s.schema import introspect
from t2s.semantic import Semantic
from t2s.viz import build_figure

st.set_page_config(page_title="Ask Your Data", page_icon="📊", layout="wide")

EXAMPLES = [
    "What was total revenue by month in 2026?",
    "Top 5 product categories by revenue",
    "Revenue by sales channel",
    "How many customers are in each segment?",
    "What are the most common return reasons?",
    "How many repeat customers do we have?",
]


@st.cache_resource(show_spinner="Reading database schema...")
def load_assistant() -> tuple[Assistant, Settings]:
    cfg = Settings.from_env()
    db = connect(cfg.database_url, cfg.timeout_s)
    sem = Semantic.load(cfg.semantic_path, cfg.feedback_path)
    schema = introspect(db, sem)
    if cfg.api_key:
        llm = AnthropicLLM(cfg.api_key, cfg.model)
    else:  # offline demo: canned answers for the sample questions
        cases = yaml.safe_load((ROOT / "eval" / "golden.yaml").read_text(encoding="utf-8"))
        cases += [dict(question=e["question"], sql=e.get(f"sql_{db.dialect}") or e.get("sql")) for e in sem.examples if e.get("question") and (e.get(f"sql_{db.dialect}") or e.get("sql"))]
        llm = DemoLLM(cases)
    return Assistant(db, llm, schema, sem, cfg), cfg


def render_result(res: Result, key: str, cfg: Settings) -> None:
    if res.clarification:
        st.info(f"🤔 {res.clarification}")
        return
    if not res.ok:
        st.error(f"I couldn't produce a valid query. Last error: {res.error}")
        _attempts(res)
        return
    st.markdown(res.summary)
    if res.assumptions:
        st.caption(f"Assumption: {res.assumptions}")
    if res.truncated:
        st.warning(f"Results capped at {cfg.max_rows:,} rows.")

    if res.chart.kind == "metric":
        st.metric(res.chart.y, f"{res.df.iloc[0, 0]:,.2f}")
    else:
        fig = build_figure(res.df, res.chart)
        if fig is not None:
            st.plotly_chart(fig, use_container_width=True, key=f"fig-{key}")
    st.dataframe(res.df, use_container_width=True, hide_index=True)

    c1, c2, c3 = st.columns([1, 1, 4])
    c1.download_button("⬇ CSV", res.df.to_csv(index=False), "result.csv", key=f"dl-{key}")
    if c2.button("👍 Save", key=f"fb-{key}", help="Save this question+SQL as a few-shot example"):
        audit.save_example(cfg.feedback_path, res.question, res.sql)
        st.toast("Saved. It will guide future questions after a restart.")
    with st.expander(f"SQL & trace  ·  {res.elapsed_s}s  ·  {len(res.attempts)} attempt(s)"):
        st.code(res.sql, language="sql")
        _attempts(res)


def _attempts(res: Result) -> None:
    for i, a in enumerate(res.attempts, 1):
        if a.stage != "ok":
            st.markdown(f"**Attempt {i} failed ({a.stage}):** {a.error}")
            st.code(a.sql, language="sql")


def main() -> None:
    st.title("📊 Ask Your Data")
    if not Settings.from_env().api_key:
        st.warning("Demo mode: no ANTHROPIC_API_KEY set, so only the sample questions in the sidebar work.")
    st.caption("Ask a business question in plain English. Queries are validated and run read-only.")

    try:
        assistant, cfg = load_assistant()
    except Exception as e:  # noqa: BLE001
        st.error(f"Setup problem: {e}")
        st.stop()

    with st.sidebar:
        st.subheader("Try asking")
        for q in EXAMPLES:
            if st.button(q, use_container_width=True):
                st.session_state["pending"] = q
        st.divider()
        st.subheader("Database")
        st.caption(f"Dialect: `{assistant.db.dialect}` · model: `{cfg.model}`")
        for t in assistant.schema.tables.values():
            with st.expander(f"{t.name} ({t.rows:,})"):
                for c in t.columns:
                    st.text(f"{c.name}  {c.type}")
        if st.button("Clear conversation"):
            st.session_state.clear()
            st.rerun()

    history = st.session_state.setdefault("history", [])  # list[Result]
    for i, r in enumerate(history):
        with st.chat_message("user"):
            st.write(r.question)
        with st.chat_message("assistant"):
            render_result(r, str(i), cfg)

    question = st.chat_input("e.g. Which product category had the most returns last quarter?") or st.session_state.pop(
        "pending", None
    )
    if question:
        with st.chat_message("user"):
            st.write(question)
        with st.chat_message("assistant"):
            with st.spinner("Writing and checking the SQL..."):
                prior = [(r.question, r.sql) for r in history if r.ok]
                res = assistant.ask(question, prior)
            render_result(res, str(len(history)), cfg)
        history.append(res)


main()
