"""Loads the business semantic layer (descriptions, glossary, few-shot examples)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_WORD = re.compile(r"[a-z0-9]+")


def tokens(text: str) -> set[str]:
    """Lower-cased word set with a naive plural strip, for cheap similarity."""
    out = set()
    for w in _WORD.findall(text.lower()):
        out.add(w[:-1] if len(w) > 3 and w.endswith("s") else w)
    return out


@dataclass
class Example:
    question: str
    sql: str


@dataclass
class Semantic:
    as_of_date: str | None = None
    blocked_columns: set[str] = field(default_factory=set)
    table_desc: dict[str, str] = field(default_factory=dict)
    column_desc: dict[tuple[str, str], str] = field(default_factory=dict)
    glossary: dict[str, str] = field(default_factory=dict)
    examples: list[dict] = field(default_factory=list)  # raw, dialect resolved on demand

    @classmethod
    def load(cls, path: Path, feedback_path: Path | None = None) -> "Semantic":
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
        raw = raw or {}
        sem = cls(
            as_of_date=str(raw["as_of_date"]) if raw.get("as_of_date") else None,
            blocked_columns={c.lower() for c in raw.get("blocked_columns", [])},
            glossary={k: " ".join(str(v).split()) for k, v in (raw.get("glossary") or {}).items()},
            examples=list(raw.get("examples") or []),
        )
        for tname, tdef in (raw.get("tables") or {}).items():
            sem.table_desc[tname.lower()] = " ".join(str(tdef.get("description", "")).split())
            for cname, cdesc in (tdef.get("columns") or {}).items():
                sem.column_desc[(tname.lower(), cname.lower())] = str(cdesc)
        # Human-approved examples captured from the UI's "save as example" button.
        if feedback_path and feedback_path.exists():
            for line in feedback_path.read_text(encoding="utf-8").splitlines():
                try:
                    sem.examples.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return sem

    def pick_examples(self, question: str, dialect: str, k: int = 3) -> list[Example]:
        """Few-shot retrieval: the k examples whose question overlaps most."""
        q = tokens(question)
        scored = []
        for ex in self.examples:
            sql = ex.get(f"sql_{dialect}") or ex.get("sql")
            if not sql or not ex.get("question"):
                continue
            overlap = len(q & tokens(ex["question"]))
            scored.append((overlap, Example(ex["question"], sql.strip())))
        scored.sort(key=lambda t: -t[0])
        return [e for _, e in scored[:k]]

    def relevant_glossary(self, question: str) -> dict[str, str]:
        q = tokens(question)
        return {t: d for t, d in self.glossary.items() if tokens(t) & q}
