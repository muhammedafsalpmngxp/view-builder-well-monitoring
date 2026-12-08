"""The sample UI (FastAPI): type a chart request, run the agents, watch every node, route, LLM call and check live,
then copy the final SQL. Binds to settings ``ui`` (127.0.0.1:8090 by default): local use only."""
from __future__ import annotations

import contextvars
import json
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from sqlviewbuilder import log, rules
from sqlviewbuilder.config import get_config
from sqlviewbuilder.runner import build, new_run_id

STATIC = Path(__file__).resolve().parent / "static"
app = FastAPI(title="SQL ViewBuilder")


class RunRequest(BaseModel):
    request: str
    area: str = ""
    outputs: list[str] = []
    no_run: bool = False


class Run:
    def __init__(self, run_id: str, body: RunRequest):
        self.id, self.body = run_id, body
        self.status = "running"
        self.started = time.time()
        self.events: list[dict[str, Any]] = []
        self.result: dict[str, Any] | None = None
        self.cond = threading.Condition()

    def add(self, event: dict[str, Any]) -> None:
        with self.cond:
            self.events.append(event)
            self.cond.notify_all()

    def summary(self) -> dict[str, Any]:
        return {"id": self.id, "request": self.body.request, "status": self.status, "started": self.started,
                "verified": (self.result or {}).get("verified"), "stop_reason": (self.result or {}).get("stop_reason")}


RUNS: dict[str, Run] = {}
_LOCK = threading.Lock()


def _work(run: Run) -> None:
    b = run.body
    try:
        with log.sink(run.add):
            res = build(b.request, area=b.area, outputs=b.outputs or None, no_run=b.no_run, run_id=run.id)
        attempts = res.state.get("attempts", [])
        best = res.state.get("best", -1)
        run.result = {"verified": res.verified, "stop_reason": res.stop_reason, "error": res.error,
                      "queries": res.queries, "out_dir": res.out_dir, "spec": res.state.get("spec", {}),
                      "best_attempt": attempts[best].get("n") if best >= 0 else None,
                      "attempts": len(attempts), "usage": res.state.get("usage", {})}
        run.status = "done"
    except Exception as exc:  # noqa: BLE001 - the page shows what went wrong
        run.result = {"verified": False, "stop_reason": "error", "error": f"{type(exc).__name__}: {exc}",
                      "queries": {}}
        run.status = "error"
        log.console.print(traceback.format_exc())
    run.add({"t": time.time(), "kind": "done", "status": run.status, **{k: run.result.get(k) for k in
                                                                         ("verified", "stop_reason", "error")}})


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/areas")
def areas() -> list[dict[str, Any]]:
    return [{"name": n, "title": a.title, "outputs": a.outputs_allowed()} for n, a in rules.index().areas.items()]


@app.post("/api/runs")
def start(body: RunRequest) -> dict[str, str]:
    if not body.request.strip():
        raise HTTPException(400, "Type a chart request.")
    with _LOCK:
        run = Run(new_run_id(body.request, body.area), body)
        RUNS[run.id] = run
    ctx = contextvars.copy_context()
    threading.Thread(target=ctx.run, args=(_work, run), daemon=True, name=f"run-{run.id}").start()
    return {"id": run.id}


def _get(run_id: str) -> Run:
    run = RUNS.get(run_id)
    if run is None:
        raise HTTPException(404, "No such run.")
    return run


@app.get("/api/runs/{run_id}/events")
def events(run_id: str) -> StreamingResponse:
    run = _get(run_id)

    def stream():
        i = 0
        while True:
            with run.cond:
                if i >= len(run.events):
                    run.cond.wait(timeout=15)
                batch = run.events[i:]
            if not batch:
                yield ": keep-alive\n\n"
                continue
            for e in batch:
                yield f"data: {json.dumps(e, ensure_ascii=False, default=str)}\n\n"
                if e.get("kind") == "done":
                    return
            i += len(batch)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/runs/{run_id}")
def run_state(run_id: str) -> dict[str, Any]:
    run = _get(run_id)
    return {**run.summary(), "result": run.result}


@app.get("/api/runs")
def runs() -> list[dict[str, Any]]:
    return [r.summary() for r in sorted(RUNS.values(), key=lambda r: r.started, reverse=True)]


def serve() -> None:
    import uvicorn

    ui = get_config().settings.ui
    log.info(f"SQL ViewBuilder UI on http://{ui.host}:{ui.port}")
    uvicorn.run(app, host=ui.host, port=ui.port, log_level="warning")
