"""executor (code, design 8.6): runs each query read-only under each test filter set.

- The exact text sent (after the parameter overrides) passes both safety checks again first. A refusal here is a bug
  in the settings or the code, so the run stops.
- The chart runs first, under the default set: if that errors, nothing else runs and the error goes to the author.
- The drilldown and the ATNM vs SC query run only under the sets where the chart ran.
- For a trend, the period labels the chart must show are read from the periods function (R05).
"""
from __future__ import annotations

import re

from sqlviewbuilder import log, safety
from sqlviewbuilder.checks.model import FAIL, check
from sqlviewbuilder.db.connection import DbUnavailable
from sqlviewbuilder.nodes.common import Deps, ordered, record, send_back, spec_of
from sqlviewbuilder.safety import params
from sqlviewbuilder.safety.gate import Refused
from sqlviewbuilder.safety.tokens import ScriptError, statements, tokenize

DEFAULT = "default"


def periods_sql(sql: str, cfg) -> str | None:
    """A read-only script giving the labels of the periods the chart reads: the chart's own DECLAREs (so the same
    dates and mode), then one SELECT on the periods function with the chart's own arguments. None when the chart
    does not call the function."""
    p = cfg.settings.periods
    try:
        toks = tokenize(sql)
    except ScriptError:
        return None
    declares = []
    for st in statements(toks):
        if st.head == "DECLARE":
            first, last = st.tokens[0], st.tokens[-1]
            declares.append(sql[first.pos:last.pos + len(last.text)] + ";")
    fn = p.function.split(".")[-1].lower()
    for i, t in enumerate(toks[:-1]):
        if t.kind in ("word", "quoted") and t.name.lower() == fn and toks[i + 1].kind == "lparen":
            level = 0
            for close in toks[i + 1:]:
                level += {"lparen": 1, "rparen": -1}.get(close.kind, 0)
                if level == 0:
                    args = sql[toks[i + 1].pos + 1:close.pos]
                    schema, name = p.function.split(".", 1)
                    return ("SET NOCOUNT ON;\n" + "\n".join(declares) +
                            f"\nSELECT [{p.label_column}] FROM [{cfg.allowlist.database}].[{schema}].[{name}]({args})"
                            f" ORDER BY [{p.order_column}] OPTION (MAXRECURSION 0);")
            return None
    return None


def _mode(sql: str, cfg) -> str:
    value = params.default_of(sql, cfg.settings.periods.mode_parameter) or ""
    return re.sub(r"^N?'(.*)'$", r"\1", value.strip()).strip().lower()


def run(state: dict, deps: Deps) -> dict:
    cfg, spec = deps.cfg, spec_of(state)
    limits = cfg.settings.limits
    tables = set(state.get("tables_ok", []))
    queries = state.get("queries", {})
    sets = [r for r in state.get("test_runs", []) if spec.kind in r["for"]]
    sets.sort(key=lambda r: r["name"] != DEFAULT)              # the default set first
    runs: dict[str, dict] = {q: {} for q in ordered(queries)}
    periods: dict[str, list[str] | None] = {}

    def stop(reason: str, msg: str) -> dict:
        log.error(msg)
        return {"runs": runs, "periods": periods, "attempts": record(state, runs=runs), "stop_reason": reason,
                "error": msg, "_summary": msg, "_status": "stop"}

    def send(sql: str, what: str):
        safety.assert_safe(sql, cfg.allowlist, limits, tables)
        return deps.run_sql(sql, limits.run_max_rows)

    for q in ordered(queries):
        for r in sets:
            name = r["name"]
            if q != "chart" and (runs["chart"].get(name) is None or runs["chart"][name]["error"]):
                continue
            sql = queries[q]
            for param, value in r["set"].items():
                sql = params.override(sql, param, value)
            try:
                res = send(sql, f"{q} @{name}")
            except Refused as exc:
                return stop("unsafe", f"The text about to be sent ({q} @{name}) failed the safety checks: {exc}")
            except DbUnavailable as exc:
                return stop("db_error", f"The database cannot be reached: {exc}")
            runs[q][name] = res.to_dict()
            log.rows(f"{q} @{name}", res.columns, res.rows[:cfg.settings.logging.rows], res.total_rows, res.ms,
                     res.error)
            if q == "chart" and name == DEFAULT and res.error:
                items = [check("R01", "chart", FAIL, "runs without error", res.error, DEFAULT)]
                attempts = record(state, runs=runs, row_checks=items)
                summary = "the chart failed under the default set: nothing else ran"
                return {"runs": runs, "periods": periods, "row_checks": items, "attempts": attempts,
                        **send_back(state, deps, attempts[-1], summary)}
            if q == "chart" and spec.kind == "trend" and not res.error:
                periods[name] = _periods(sql, name, cfg, send)

    sent = sum(len(v) for v in runs.values())
    errors = sum(1 for v in runs.values() for res in v.values() if res["error"])
    return {"runs": runs, "periods": periods, "attempts": record(state, runs=runs),
            "_summary": f"{sent} runs, {errors} with an error", "_status": "warn" if errors else "ok"}


def _periods(chart_sql: str, name: str, cfg, send) -> list[str] | None:
    p = cfg.settings.periods
    if _mode(chart_sql, cfg) == p.total_mode.lower():
        return [p.total_label]
    script = periods_sql(chart_sql, cfg)
    if script is None:
        log.warn(f"periods @{name}: the chart does not call {p.function}; R05 is skipped")
        return None
    try:
        res = send(script, f"periods @{name}")
    except (Refused, DbUnavailable) as exc:
        log.warn(f"periods @{name}: not read ({exc}); R05 is skipped")
        return None
    if res.error:
        log.warn(f"periods @{name}: {res.error}; R05 is skipped")
        return None
    return [str(row[0]) for row in res.rows]
