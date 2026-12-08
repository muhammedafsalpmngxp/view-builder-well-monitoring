"""build(): one request, start to finish. The CLI and the UI both call it."""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from sqlviewbuilder import log, rules
from sqlviewbuilder.cache import context
from sqlviewbuilder.config import Config, get_config
from sqlviewbuilder.db.connection import run_query
from sqlviewbuilder.graph import Deps, run_graph
from sqlviewbuilder.llm import Llm
from sqlviewbuilder.output import writer
from sqlviewbuilder.trace import Trace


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
        area = "none"
    digest = hashlib.sha256(f"{request}|{time.time_ns()}".encode()).hexdigest()[:6]
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{area}-{digest}"


def build(request: str, *, area: str = "", outputs: list[str] | None = None, no_run: bool = False,
          run_id: str = "", cfg: Config | None = None, llm: Any = None,
          run_sql: Callable | None = None, load_cache: Callable | None = None) -> RunResult:
    cfg = cfg or get_config()
    log.configure(cfg.settings.logging.prompts, cfg.settings.logging.rows)
    run_id = run_id or new_run_id(request, area)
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
    queries = state["attempts"][best].get("queries", {}) if best >= 0 else {}
    return RunResult(run_id=run_id, out_dir=str(folder), verified=bool(state.get("verified")),
                     stop_reason=state.get("stop_reason", ""), error=state.get("error", ""), queries=queries,
                     state=state)
