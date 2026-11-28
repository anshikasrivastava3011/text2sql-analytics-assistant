"""Append-only JSONL audit log: who asked what, which SQL ran, and how it went."""
from __future__ import annotations

import json
import time
from pathlib import Path


def log(path: Path, record: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **record}, default=str) + "\n")
    except OSError:
        pass  # auditing must never break a user query


def save_example(path: Path, question: str, sql: str) -> None:
    """Persist a human-approved (question, sql) pair; it becomes a few-shot example."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"question": question, "sql": sql}) + "\n")
