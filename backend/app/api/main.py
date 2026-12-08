"""The sample UI (FastAPI): type a chart request, run the agents, watch every node, route, LLM call and check live,
then copy the final SQL. Binds to settings ``ui`` (127.0.0.1:8090 by default): local use only.

Service endpoints: ``/api/health`` (always up), ``/api/ready`` (prompts, rules, settings and the database; 503 when
something is missing) and ``/api/info`` (subjects, budgets, limits; never a secret or a model name).
When SVB_API_KEY is set, every other /api route needs it as the X-API-Key header (or ``?api_key=`` for the event
stream, which a browser cannot send headers with). Other sites may call the API only when settings ui.cors_origins
lists them."""
from __future__ import annotations

import contextvars
import hmac
import json
import threading
import time
import traceback
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from app import __version__, rules
from app import observability as log
from app.config import get_config
from app.db.connection import clean_error, run_query
from app.graph import prompts
from app.runner import build, new_run_id

PING_SQL = "SET NOCOUNT ON;\nSELECT 1 AS [ok];"


class Cors:
    """Adds the CORS headers for the origins in settings ui.cors_origins, read on each request (so the settings are
    never read when this module is imported). Answers their preflight requests. Other origins get no header."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        origin = headers.get(b"origin", b"").decode("latin-1")
        if not origin or origin not in get_config().settings.ui.cors_origins:
            return await self.inner(scope, receive, send)
        allow = [(b"access-control-allow-origin", origin.encode("latin-1")), (b"vary", b"Origin")]
        if scope["method"] == "OPTIONS" and b"access-control-request-method" in headers:
            await send({"type": "http.response.start", "status": 204, "headers": allow + [
                (b"access-control-allow-methods", b"GET, POST, OPTIONS"),
                (b"access-control-allow-headers", b"Content-Type, X-API-Key"),
                (b"access-control-max-age", b"600")]})
            await send({"type": "http.response.body", "body": b""})
            return

        async def send_with_cors(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), *allow]}
            await send(message)

        await self.inner(scope, receive, send_with_cors)


def require_key(request: Request) -> None:
    """Nothing to do when SVB_API_KEY is blank. Otherwise the X-API-Key header (or ``?api_key=``) must match."""
    key = get_config().env.api_key
    if not key:
        return
    given = request.headers.get("x-api-key") or request.query_params.get("api_key") or ""
    if not hmac.compare_digest(given.encode("utf-8"), key.encode("utf-8")):
        raise HTTPException(401, "A valid API key is needed (X-API-Key).")


KEYED = [Depends(require_key)]

app = FastAPI(title="SQL ViewBuilder")
app.add_middleware(Cors)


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
    return FileResponse(get_config().path(get_config().settings.ui.frontend_dir, "index.html"))


@app.get("/api/health")
def health() -> dict[str, Any]:
    """Up while the server serves. ``auth`` tells the page whether to ask for the API key."""
    return {"status": "ok", "auth": bool(get_config().env.api_key)}


@app.get("/api/ready")
def ready() -> JSONResponse:
    """Whether a build can run now: prompts match the code, rules files present, model and database settings set,
    and the database answers SELECT 1. 503 with the failing checks otherwise. Never shows a setting's value."""
    cfg = get_config()
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    try:
        prompts.check()
        add("prompts", True)
    except Exception as exc:  # noqa: BLE001 - the reason is the answer
        add("prompts", False, str(exc))
    for name, area in rules.index().areas.items():
        try:
            rules.rules_text(area)
            add(f"rules {name}", True)
        except rules.NoRules as exc:
            add(f"rules {name}", False, str(exc))
    add("llm settings", cfg.env.llm.ready, "" if cfg.env.llm.ready else "set SVB_LLM_API_KEY and SVB_LLM_MODEL")
    add("database settings", cfg.env.db.ready,
        "" if cfg.env.db.ready else "set SVB_DB_SERVER, SVB_DB_USER and SVB_DB_PASSWORD")
    if cfg.env.db.ready:
        try:
            res = run_query(PING_SQL, max_rows=1, cfg=cfg)
            add("database", not res.error and res.rows == [[1]], res.error)
        except Exception as exc:  # noqa: BLE001 - unreachable, refused, driver missing: all are "not ready"
            add("database", False, clean_error(str(exc), cfg.env.db))
    ok = all(c["ok"] for c in checks)
    return JSONResponse({"ready": ok, "checks": checks}, status_code=200 if ok else 503)


@app.get("/api/info", dependencies=KEYED)
def info() -> dict[str, Any]:
    """What this server is set up to do. No secret, server, user or model name."""
    cfg = get_config()
    b, lim = cfg.settings.budget, cfg.settings.limits
    return {"name": "SQL ViewBuilder", "version": __version__, "areas": areas(),
            "budget": {"max_author_calls": b.max_author_calls, "max_verifier_repairs": b.max_verifier_repairs,
                       "planner_retries": b.planner_retries, "verifier_reformat": b.verifier_reformat},
            "limits": {"run_max_rows": lim.run_max_rows, "run_timeout_seconds": lim.run_timeout_seconds},
            "auth": bool(cfg.env.api_key)}


@app.get("/api/areas", dependencies=KEYED)
def areas() -> list[dict[str, Any]]:
    return [{"name": n, "title": a.title, "outputs": a.outputs_allowed()} for n, a in rules.index().areas.items()]


@app.post("/api/runs", dependencies=KEYED)
def start(body: RunRequest) -> dict[str, str]:
    if not body.request.strip():
        raise HTTPException(400, "Type a chart request.")
    cap = max(1, get_config().settings.ui.max_parallel_runs)
    with _LOCK:
        running = sum(1 for r in RUNS.values() if r.status == "running")
        if running >= cap:
            raise HTTPException(429, f"{running} run(s) are still running (settings ui.max_parallel_runs = {cap}): "
                                     "wait for one to end.")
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


@app.get("/api/runs/{run_id}/events", dependencies=KEYED)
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


@app.get("/api/runs/{run_id}", dependencies=KEYED)
def run_state(run_id: str) -> dict[str, Any]:
    run = _get(run_id)
    return {**run.summary(), "result": run.result}


@app.get("/api/runs", dependencies=KEYED)
def runs() -> list[dict[str, Any]]:
    return [r.summary() for r in sorted(RUNS.values(), key=lambda r: r.started, reverse=True)]


def serve() -> None:
    import uvicorn

    ui = get_config().settings.ui
    log.info(f"SQL ViewBuilder UI on http://{ui.host}:{ui.port}")
    uvicorn.run(app, host=ui.host, port=ui.port, log_level="warning")
