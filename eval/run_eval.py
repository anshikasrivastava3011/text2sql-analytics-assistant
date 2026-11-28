"""Execution-accuracy benchmark.  python eval/run_eval.py   (needs ANTHROPIC_API_KEY)

For each golden question: generate SQL, run it, run the reference SQL, and compare the
result sets ignoring row order, column names and float noise. Prints per-question
pass/fail, attempts used (self-repair), and the overall score - run it after every
prompt or semantic-layer change to catch regressions.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from t2s.agent import Assistant  # noqa: E402
from t2s.config import Settings  # noqa: E402
from t2s.db import connect  # noqa: E402
from t2s.llm import AnthropicLLM  # noqa: E402
from t2s.schema import introspect  # noqa: E402
from t2s.semantic import Semantic  # noqa: E402


def canon(df: pd.DataFrame) -> list[tuple]:
    rows = [tuple(round(float(v), 2) if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)
                  for v in r) for r in df.itertuples(index=False)]
    return sorted(rows, key=str)


def main() -> int:
    cfg = Settings.from_env()
    db = connect(cfg.database_url, cfg.timeout_s)
    sem = Semantic.load(cfg.semantic_path)  # no feedback examples: keep the benchmark honest
    schema = introspect(db, sem)
    bot = Assistant(db, AnthropicLLM(cfg.api_key, cfg.model), schema, sem,
                    type(cfg)(**{**cfg.__dict__, "summarize_with_data": False}))
    cases = yaml.safe_load((ROOT / "eval" / "golden.yaml").read_text(encoding="utf-8"))
    passed = 0
    for c in cases:
        r = bot.ask(c["question"])
        ok = r.ok and canon(r.df) == canon(db.run(c["sql"]))
        passed += ok
        why = "" if ok else f"  <- {r.error or r.clarification or 'result differs'}"
        print(f"{'PASS' if ok else 'FAIL'}  [{len(r.attempts)} try]  {c['question']}{why}")
    print(f"\nExecution accuracy: {passed}/{len(cases)} = {passed / len(cases):.0%}")
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
