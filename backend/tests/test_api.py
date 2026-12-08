"""The service endpoints: health, readiness, info, the optional API key and CORS. No real database or model."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.api import main as server
from app.config import reset_config
from app.db.connection import DbUnavailable, QueryResult

from test_ui import fake_build

KEY = "test-key-7f3a"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(server, "build", fake_build)
    return TestClient(server.app)


@pytest.fixture
def keyed(monkeypatch, client):
    monkeypatch.setenv("SVB_API_KEY", KEY)
    reset_config()
    return client


# ── health and info ──────────────────────────────────────────────────────────────────────────────────────────────

def test_health_is_always_up_and_says_whether_a_key_is_needed(client, keyed):
    body = keyed.get("/api/health").json()
    assert body == {"status": "ok", "auth": True}


def test_info_lists_the_subjects_and_budgets_but_no_secret(client, monkeypatch):
    monkeypatch.setenv("SVB_LLM_MODEL", "secret-model-name")
    monkeypatch.setenv("SVB_DB_SERVER", "secret-server")
    reset_config()
    info = client.get("/api/info").json()
    assert [a["name"] for a in info["areas"]] == ["flaf"]
    assert info["budget"]["max_author_calls"] == 4 and info["budget"]["max_verifier_repairs"] == 2
    assert "agents" not in info and "fast_model_set" not in info     # one model: nothing per agent to show
    assert info["auth"] is False
    text = json.dumps(info)
    assert "secret-model-name" not in text and "secret-server" not in text


# ── readiness ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_not_ready_without_the_model_and_database_settings(client):
    resp = client.get("/api/ready")
    assert resp.status_code == 503
    checks = {c["name"]: c for c in resp.json()["checks"]}
    assert checks["prompts"]["ok"] and checks["rules flaf"]["ok"]
    assert not checks["llm settings"]["ok"] and not checks["database settings"]["ok"]
    assert "database" not in checks                           # no settings: the database is not tried


@pytest.fixture
def configured(monkeypatch):
    for name, value in {"SVB_LLM_API_KEY": "k", "SVB_LLM_MODEL": "m", "SVB_DB_SERVER": "db.test",
                        "SVB_DB_USER": "reader", "SVB_DB_PASSWORD": "pw"}.items():
        monkeypatch.setenv(name, value)
    reset_config()


def test_ready_when_everything_answers(client, configured, monkeypatch):
    sent = []
    monkeypatch.setattr(server, "run_query", lambda sql, **kw: sent.append(sql) or QueryResult(rows=[[1]],
                                                                                              result_sets=1))
    resp = client.get("/api/ready")
    assert resp.status_code == 200 and resp.json()["ready"] is True
    assert sent == ["SET NOCOUNT ON;\nSELECT 1 AS [ok];"]


def test_not_ready_when_the_database_cannot_be_reached(client, configured, monkeypatch):
    def down(sql, **kw):
        raise DbUnavailable("Cannot connect to the database: Login timeout expired")
    monkeypatch.setattr(server, "run_query", down)
    resp = client.get("/api/ready")
    assert resp.status_code == 503
    db = next(c for c in resp.json()["checks"] if c["name"] == "database")
    assert not db["ok"] and "Login timeout expired" in db["detail"]


# ── the optional API key ─────────────────────────────────────────────────────────────────────────────────────────

def test_without_a_key_setting_everything_is_open(client):
    assert client.get("/api/areas").status_code == 200
    assert client.get("/api/runs").status_code == 200


def test_with_a_key_the_api_needs_it(keyed):
    assert keyed.get("/api/areas").status_code == 401
    assert keyed.get("/api/info").status_code == 401
    assert keyed.post("/api/runs", json={"request": "FLAF by month"}).status_code == 401
    assert keyed.get("/api/areas", headers={"X-API-Key": "wrong"}).status_code == 401
    assert keyed.get("/api/areas", headers={"X-API-Key": KEY}).status_code == 200


def test_the_page_health_and_readiness_stay_open_with_a_key(keyed):
    assert keyed.get("/").status_code == 200
    assert keyed.get("/api/health").status_code == 200
    assert keyed.get("/api/ready").status_code in (200, 503)


def test_a_keyed_run_streams_its_events_with_the_key_in_the_query(keyed):
    run_id = keyed.post("/api/runs", json={"request": "FLAF by month"}, headers={"X-API-Key": KEY}).json()["id"]
    assert keyed.get(f"/api/runs/{run_id}/events").status_code == 401
    with keyed.stream("GET", f"/api/runs/{run_id}/events?api_key={KEY}") as resp:
        kinds = [json.loads(line[6:])["kind"] for line in resp.iter_lines() if line.startswith("data: ")]
    assert kinds[-1] == "done"


# ── CORS ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_no_cors_header_unless_an_origin_is_listed(client):
    resp = client.get("/api/health", headers={"Origin": "http://elsewhere.test"})
    assert "access-control-allow-origin" not in resp.headers


def test_a_listed_origin_gets_the_cors_header_and_its_preflight(client):
    from app.config import get_config
    get_config().settings.ui.cors_origins = ["http://dash.test"]
    resp = client.get("/api/health", headers={"Origin": "http://dash.test"})
    assert resp.headers["access-control-allow-origin"] == "http://dash.test"
    pre = client.options("/api/runs", headers={"Origin": "http://dash.test", "Access-Control-Request-Method": "POST",
                                               "Access-Control-Request-Headers": "content-type, x-api-key"})
    assert pre.status_code == 204 and pre.headers["access-control-allow-origin"] == "http://dash.test"
    assert "X-API-Key" in pre.headers["access-control-allow-headers"]
    other = client.get("/api/health", headers={"Origin": "http://elsewhere.test"})
    assert "access-control-allow-origin" not in other.headers


def test_info_shows_a_budget_set_in_env(client, monkeypatch):
    monkeypatch.setenv("SVB_MAX_AUTHOR_CALLS", "5")
    monkeypatch.setenv("SVB_MAX_VERIFIER_REPAIRS", "1")
    reset_config()
    info = client.get("/api/info").json()
    assert info["budget"]["max_author_calls"] == 5 and info["budget"]["max_verifier_repairs"] == 1


# ── parallel runs (bug fix 2026-12-08: there was no cap) ─────────────────────────────────────────────────────────

def test_a_run_over_the_parallel_cap_is_refused_with_429(client, monkeypatch):
    monkeypatch.setattr(server, "RUNS", {})
    cap = server.get_config().settings.ui.max_parallel_runs
    assert cap >= 1
    for i in range(cap):
        busy = server.Run(f"busy-{i}", server.RunRequest(request="x"))
        server.RUNS[busy.id] = busy                              # still "running"
    resp = client.post("/api/runs", json={"request": "FLAF issued by month"})
    assert resp.status_code == 429 and "running" in resp.json()["detail"]
    server.RUNS["busy-0"].status = "done"
    assert client.post("/api/runs", json={"request": "FLAF issued by month"}).status_code == 200
