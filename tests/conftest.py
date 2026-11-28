import dataclasses
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from t2s.config import Settings  # noqa: E402
from t2s.db import connect  # noqa: E402
from t2s.schema import introspect  # noqa: E402
from t2s.semantic import Semantic  # noqa: E402


@pytest.fixture(scope="session")
def demo_db():
    db_path = ROOT / "data" / "demo.db"
    if not db_path.exists():
        import subprocess

        subprocess.run([sys.executable, str(ROOT / "scripts" / "seed.py")], check=True)
    return connect(f"sqlite:///{db_path.as_posix()}", timeout_s=10)


@pytest.fixture(scope="session")
def sem():
    return Semantic.load(ROOT / "semantic_layer.yaml")


@pytest.fixture(scope="session")
def schema(demo_db, sem):
    return introspect(demo_db, sem)


@pytest.fixture
def cfg(tmp_path):
    base = Settings.from_env()
    return dataclasses.replace(base, audit_path=tmp_path / "audit.jsonl", max_repairs=2, max_rows=500)
