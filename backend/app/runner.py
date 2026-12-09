"""build(): one request, start to finish. The CLI and the UI both call it."""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from app import rules
from app import observability as log
from app.cache import context
from app.config import Config, get_config
from app.db.connection import run_query
from app.graph.build import Deps, run_graph
from app.graph.nodes._common import answer_queries
from app.llm import Llm
from app.output import writer
from app.tracing import Trace


@dataclass
class RunResult:
    run_id: str
    out_dir: str
    verified: bool
    stop_reason: str
    error: str = ""
    queries: dict[str, str] = field(default_factory=dict)
    state: dict[str, Any] = field(default_factory=dict)


def new_run_id(request: str, area_hint: str = "") -> str:
    """YYYYMMDD-HHMMSS-<area>-<short hash>."""
    try:
        area = rules.pick_area(request, area_hint).name
    except rules.NoRules:
        area = "auto"                       # no keyword: the router node decides (maybe with the model)
    digest = hashlib.sha256(f"{request}|{time.time_ns()}".encode()).hexdigest()[:6]
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{area}-{digest}"


def build(request: str, *, area: str = "", outputs: list[str] | None = None, no_run: bool = False,
          run_id: str = "", cfg: Config | None = None, llm: Any = None,
          run_sql: Callable | None = None, load_cache: Callable | None = None) -> RunResult:
    cfg = cfg or get_config()
    lg = cfg.settings.logging
    log.configure(lg.prompts, lg.rows)
    log.configure_file(cfg.path(lg.file) if lg.file else None, lg.file_max_bytes, lg.file_backups,
                       lg.file_line_chars)
    run_id = run_id or new_run_id(request, area)
    with log.run_context(run_id):
        return _build(request, cfg, run_id, area, outputs, no_run, llm, run_sql, load_cache)


def _build(request: str, cfg: Config, run_id: str, area: str, outputs: list[str] | None, no_run: bool, llm: Any,
           run_sql: Callable | None, load_cache: Callable | None) -> RunResult:
    folder = cfg.path(cfg.settings.output.get("dir", "out"), run_id)
    llm = llm or Llm(cfg, out_dir=folder)
    deps = Deps(
        cfg=cfg, llm=llm,
        run_sql=run_sql or (lambda sql, max_rows: run_query(sql, max_rows=max_rows, cfg=cfg)),
        load_cache=load_cache or (lambda a: context.ensure(cfg, a)),
        write=lambda state: writer.write(state, folder, cfg.settings.logging.rows),
    )
    trace = Trace()
    log.info(f"run {run_id}: {request}")
    with log.sink(trace):
        state = run_graph(deps, request, run_id=run_id, area_hint=area, outputs_limit=outputs, no_run=no_run)
    Path(folder).mkdir(parents=True, exist_ok=True)
    trace.write(folder)
    best = state.get("best", -1)
    queries = answer_queries(state["attempts"][best]) if best >= 0 else {}   # refused SQL is never the answer
    return RunResult(run_id=run_id, out_dir=str(folder), verified=bool(state.get("verified")),
                     stop_reason=state.get("stop_reason", ""), error=state.get("error", ""), queries=queries,
                     state=state)
