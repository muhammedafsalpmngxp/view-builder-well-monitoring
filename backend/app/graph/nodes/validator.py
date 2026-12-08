"""validator (code, design 8.4): both safety checks on every query. Any FAIL goes back without touching the database."""
from __future__ import annotations

from app import safety
from app import observability as log
from app.checks.model import FAIL, PASS, check, counts, fails
from app.graph.nodes._common import Deps, ordered, record, send_back


def run(state: dict, deps: Deps) -> dict:
    cfg = deps.cfg
    queries = state.get("queries", {})
    items = []
    for q in ordered(queries):
        gate, tree = safety.validate(queries[q], cfg.allowlist, cfg.settings.limits, set(state.get("tables_ok", [])))
        items.append(check("V01", q, FAIL if gate else PASS, "statement shapes", "; ".join(gate)))
        items.append(check("V02", q, FAIL if tree else PASS, "syntax tree", "; ".join(tree)))
    log.checks("validator", items)
    attempts = record(state, validation=items)
    c = counts(items)
    summary = f"{len(items)} checks: {c['FAIL']} FAIL"
    out = {"validation": items, "attempts": attempts, "_summary": summary}
    if fails(items):
        out.update(send_back(state, deps, attempts[-1], summary))
    return out
