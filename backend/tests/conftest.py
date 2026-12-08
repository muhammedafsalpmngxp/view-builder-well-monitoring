"""Shared test fixtures.

No test may reach the real database or the real model: every test runs with the secrets in the environment set to
empty, so ``load_dotenv(override=False)`` never fills them from ``.env`` and ``DbEnv.ready``/``LlmEnv.ready`` stay
False. Live tests (marked ``live``) are skipped unless SVB_LIVE_TESTS=1.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from app import config, rules
from app.graph import prompts
from app.db.connection import QueryResult

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
SECRET_VARS = ("SVB_DB_SERVER", "SVB_DB_USER", "SVB_DB_PASSWORD", "SVB_LLM_API_KEY", "SVB_API_KEY")


def reset_caches() -> None:
    config.reset_config()
    prompts.reset()
    rules.index.cache_clear()


def pytest_collection_modifyitems(config, items):  # noqa: ARG001 - pytest hook signature
    if os.environ.get("SVB_LIVE_TESTS") == "1":
        return
    skip = pytest.mark.skip(reason="live test: set SVB_LIVE_TESTS=1 and fill .env")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def _isolated(request, monkeypatch):
    """Secrets empty (unless the test is live) and every cached file read again."""
    if "live" not in request.keywords:
        for name in SECRET_VARS:
            monkeypatch.setenv(name, "")
    monkeypatch.setenv("SVB_LOG_FILE", "")           # no test writes the real logs/ file
    for name in ("SVB_MAX_AUTHOR_CALLS", "SVB_MAX_VERIFIER_REPAIRS"):
        monkeypatch.setenv(name, "")                  # budgets come from settings.yaml unless a test sets them
    reset_caches()
    yield
    reset_caches()


@pytest.fixture
def cfg():
    return config.get_config()


@pytest.fixture
def flaf():
    return rules.area("flaf")


@pytest.fixture
def tmp_home(tmp_path, monkeypatch):
    """A copy of the project's config, prompts and domain index (rules) in a temp folder, used as SVB_HOME."""
    for folder in ("config", "prompts"):
        shutil.copytree(ROOT / folder, tmp_path / folder)
    (tmp_path / "domain").mkdir()
    shutil.copy(ROOT / "domain" / "index.yaml", tmp_path / "domain" / "index.yaml")
    monkeypatch.setenv("SVB_HOME", str(tmp_path))
    reset_caches()
    return tmp_path


def good_sql(name: str) -> str:
    return (FIXTURES / "sql_good" / name).read_text(encoding="utf-8")


class FakeDb:
    """Scripted results for RunSql callables: the first rule whose text is in the SQL answers. Records every SQL."""

    def __init__(self, rules_: list[tuple[str, QueryResult]] | None = None):
        self.rules = list(rules_ or [])
        self.sent: list[str] = []

    def add(self, contains: str, columns: list[str], rows: list[list], error: str = "") -> "FakeDb":
        self.rules.append((contains, QueryResult(columns=columns, rows=rows, total_rows=len(rows),
                                                 result_sets=0 if error else 1, error=error)))
        return self

    def __call__(self, sql: str, max_rows: int = 100000) -> QueryResult:
        self.sent.append(sql)
        for contains, result in self.rules:
            if contains in sql:
                rows = result.rows[:max_rows]
                return QueryResult(columns=list(result.columns), rows=[list(r) for r in rows],
                                   total_rows=result.total_rows, result_sets=result.result_sets,
                                   error=result.error, truncated=result.total_rows > len(rows))
        raise AssertionError(f"FakeDb has no answer for: {sql[:200]}")
