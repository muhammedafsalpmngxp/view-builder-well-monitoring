"""The UI routes, with build() replaced by a fake that logs a little and returns a result."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

from sqlviewbuilder import log
from sqlviewbuilder.runner import RunResult
from sqlviewbuilder.ui import server


def fake_build(request, **kw):
    log.node_start("planner")
    log.node_end("planner", 3, "trend · 2 measures")
    return RunResult(run_id=kw["run_id"], out_dir="out/x", verified=True, stop_reason="verified",
                     queries={"chart": "SELECT 1 AS [x];"}, state={"attempts": [{"n": 1}], "best": 0})


def test_page_areas_run_events_and_result(monkeypatch):
    monkeypatch.setattr(server, "build", fake_build)
    client = TestClient(server.app)
    assert "SQL ViewBuilder" in client.get("/").text
    assert any(a["name"] == "flaf" for a in client.get("/api/areas").json())
    assert client.post("/api/runs", json={"request": "  "}).status_code == 400
    run_id = client.post("/api/runs", json={"request": "FLAF issued by month"}).json()["id"]
    with client.stream("GET", f"/api/runs/{run_id}/events") as resp:
        events = [json.loads(line[6:]) for line in resp.iter_lines() if line.startswith("data: ")]
    assert [e["kind"] for e in events] == ["node_start", "node_end", "done"]
    state = client.get(f"/api/runs/{run_id}").json()
    assert state["status"] == "done" and state["result"]["queries"]["chart"].startswith("SELECT")
    assert client.get("/api/runs").json()[0]["id"] == run_id
    assert client.get("/api/runs/nope").status_code == 404
