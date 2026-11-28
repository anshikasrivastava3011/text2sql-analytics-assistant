from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    database_url: str
    model: str
    api_key: str
    max_rows: int
    timeout_s: int
    max_repairs: int
    summarize_with_data: bool
    semantic_path: Path
    audit_path: Path
    feedback_path: Path

    @classmethod
    def from_env(cls) -> "Settings":
        try:
            from dotenv import load_dotenv

            load_dotenv(ROOT / ".env")
        except ImportError:  # dotenv is optional
            pass
        data = ROOT / "data"
        return cls(
            database_url=os.getenv("DATABASE_URL", f"sqlite:///{(data / 'demo.db').as_posix()}"),
            model=os.getenv("T2S_MODEL", "claude-sonnet-5-5"),
            api_key=os.getenv("ANTHROPIC_API_KEY", ""),
            max_rows=int(os.getenv("T2S_MAX_ROWS", "1000")),
            timeout_s=int(os.getenv("T2S_TIMEOUT_S", "15")),
            max_repairs=int(os.getenv("T2S_MAX_REPAIRS", "2")),
            summarize_with_data=_bool("T2S_SUMMARIZE_WITH_DATA", True),
            semantic_path=ROOT / "semantic_layer.yaml",
            audit_path=data / "audit.jsonl",
            feedback_path=data / "feedback.jsonl",
        )
