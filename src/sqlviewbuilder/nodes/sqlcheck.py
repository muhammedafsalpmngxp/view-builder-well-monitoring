"""sqlcheck (code, design 8.5): the business-rule checks a program can make before running anything."""
from __future__ import annotations

from sqlviewbuilder import log
from sqlviewbuilder.checks.model import counts, fails
from sqlviewbuilder.checks.static import run_static
from sqlviewbuilder.nodes.common import Deps, area_of, record, send_back, spec_of


def run(state: dict, deps: Deps) -> dict:
    items = run_static(state.get("queries", {}), spec_of(state), area_of(state), deps.cfg.settings,
                       state.get("known_corpus", ""))
    log.checks("sqlcheck", items)
    attempts = record(state, static_checks=items)
    c = counts(items)
    summary = f"{len(items)} checks: {c['FAIL']} FAIL, {c['WARN']} WARN"
    out = {"static_checks": items, "attempts": attempts, "_summary": summary}
    if fails(items):
        out.update(send_back(state, deps, attempts[-1], summary))
    elif state.get("no_run"):
        out.update(stop_reason="no_run", _summary=summary + "; --no-run: nothing is sent to the database",
                   _status="stop")
    return out
