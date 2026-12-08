"""The rotating log file: every event of every run, one line each, tagged with the run id, kept to a size."""
from __future__ import annotations

import json

import pytest

from app import observability as log
from app.config import get_config, reset_config
from app.runner import build

from test_graph_routing import GOOD, PASS, REQUEST, FakeLlm, c_db, c_spec, flaf_cache


@pytest.fixture
def log_file(tmp_path):
    path = tmp_path / "logs" / "svb.log"
    log.configure_file(path, max_bytes=1_000_000, backups=2, line_chars=2000)
    yield path
    log.configure_file(None)


def lines(path):
    return path.read_text(encoding="utf-8").splitlines()


def test_each_event_is_one_line_with_the_run_id(log_file):
    with log.run_context("20261208-101010-flaf-abc123"):
        log.node_end("planner", 12, "status · 1 measure(s)")
        log.warn("a warning")
    rows = lines(log_file)
    assert len(rows) == 2
    assert "run=20261208-101010-flaf-abc123" in rows[0] and "node_end" in rows[0]
    data = json.loads(rows[0].split(" node_end ", 1)[1])
    assert data == {"node": "planner", "ms": 12, "summary": "status · 1 measure(s)", "status": "ok"}
    assert "warn" in rows[1] and "a warning" in rows[1]


def test_events_outside_a_run_say_so(log_file):
    log.info("started")
    assert "run=-" in lines(log_file)[0]


def test_a_long_line_is_cut(tmp_path):
    path = tmp_path / "svb.log"
    log.configure_file(path, max_bytes=1_000_000, backups=1, line_chars=300)
    try:
        log.sql("attempt 1 · chart", "SELECT 1 " * 500)
    finally:
        log.configure_file(None)
    row = lines(path)[0]
    assert len(row) <= 300 + 40 and row.endswith("…")


def test_the_file_rotates_at_its_size(tmp_path):
    path = tmp_path / "svb.log"
    log.configure_file(path, max_bytes=2000, backups=2, line_chars=500)
    try:
        for i in range(60):
            log.info(f"message number {i} " + "x" * 80)
    finally:
        log.configure_file(None)
    assert path.exists() and (tmp_path / "svb.log.1").exists() and (tmp_path / "svb.log.2").exists()
    assert not (tmp_path / "svb.log.3").exists()


def test_no_file_means_nothing_is_written(tmp_path):
    log.configure_file(None)
    log.info("nowhere")
    assert list(tmp_path.iterdir()) == []


def test_a_build_writes_its_events_to_the_file_from_the_settings(cfg, flaf, tmp_path, monkeypatch):
    monkeypatch.setenv("SVB_LOG_FILE", str(tmp_path / "logs" / "run.log"))
    reset_config()
    llm = FakeLlm(planner=[c_spec()], sql_author=[GOOD], verifier=[PASS])
    res = build(REQUEST, cfg=get_config(), llm=llm, run_sql=c_db(), load_cache=lambda a: flaf_cache(flaf),
                run_id="20261208-000000-flaf-test01")
    try:
        rows = lines(tmp_path / "logs" / "run.log")
    finally:
        log.configure_file(None)
    assert res.verified
    assert all("run=20261208-000000-flaf-test01" in r for r in rows)
    assert any(" node_end " in r and '"node": "finalize"' in r for r in rows)


def test_the_tests_never_write_the_real_log_file():
    assert get_config().settings.logging.file == ""          # conftest sets SVB_LOG_FILE to blank


def test_the_settings_turn_the_file_on_by_default(monkeypatch):
    monkeypatch.delenv("SVB_LOG_FILE", raising=False)
    reset_config()
    assert get_config().settings.logging.file == "logs/sqlviewbuilder.log"
