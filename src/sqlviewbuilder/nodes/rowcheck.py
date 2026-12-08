"""rowcheck (code, design 8.7): R01-R15 on the real results."""
from __future__ import annotations

from sqlviewbuilder import log
from sqlviewbuilder.checks.model import counts, fails
from sqlviewbuilder.checks.rows import RowCtx, run_rows
from sqlviewbuilder.nodes.common import Deps, record, send_back, spec_of


def run(state: dict, deps: Deps) -> dict:
    ctx = RowCtx(spec=spec_of(state), settings=deps.cfg.settings, runs=state.get("runs", {}),
                 periods=state.get("periods", {}), cluster_count=state.get("cluster_count", 0))
    items = run_rows(ctx)
    log.checks("rowcheck", items)
    attempts = record(state, row_checks=items)
    c = counts(items)
    summary = f"{len(items)} checks: {c['FAIL']} FAIL, {c['WARN']} WARN"
    out = {"row_checks": items, "attempts": attempts, "_summary": summary}
    if fails(items):
        out.update(send_back(state, deps, attempts[-1], summary))
    return out
