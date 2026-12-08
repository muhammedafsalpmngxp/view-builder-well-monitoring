"""sql_author (LLM, design 8.3): writes the queries. Each call is one attempt under the budget; a reply that cannot
be read is an attempt too. A reply that repeats earlier SQL ends the run, unless all that went wrong last time was a
temporary database error (settings limits.transient_db_errors): then the same SQL runs again."""
from __future__ import annotations

from app import observability as log
from app.graph import prompts
from app.checks.model import FAIL, check
from app.graph.nodes._common import (Deps, area_of, check_calls_spent, dumps, normalized, only_transient_errors,
                                     ordered, spec_of)
from app.output.parse import ParseError, layout, parse_author


def parameter_lines(area, spec) -> str:
    """The dashboard parameters for this kind of chart. The defaults are the rules' own (worked out from today)."""
    return "\n".join(f"DECLARE @{n} {t} = ...;" for n, t in area.params_for(spec.kind, spec.wants_sc).items())


def test_runs_text(test_runs: list[dict], kind: str) -> str:
    lines = []
    for r in test_runs:
        if kind in r["for"]:
            sets = ", ".join(f"@{k} = {v}" for k, v in r["set"].items())
            lines.append(f"- {r['name']}: {sets or 'the defaults'}")
    return "\n".join(lines)


def run(state: dict, deps: Deps) -> dict:
    cfg, area, spec = deps.cfg, area_of(state), spec_of(state)
    outputs = spec.outputs
    system = prompts.system("sql_author", state["rules_text"])
    request = prompts.message("author_request", SCHEMA=state["schema_block"], SPEC=dumps(state["spec"]),
                              OUTPUTS=", ".join(outputs), PARAMETERS=parameter_lines(area, spec),
                              TEST_RUNS=test_runs_text(state["test_runs"], spec.kind), LAYOUT=layout(outputs))
    final = prompts.message("author_final")
    feedback = state.get("feedback", "")
    history = None
    if state.get("parse_error"):                        # a reformat: the bad reply and what was wrong with it
        # the problems of the attempt before the unreadable reply are still to be fixed: keep them in the request
        retry = state.get("retry_feedback", "")
        history = [("assistant", state.get("reply_raw", "")), ("user", feedback)]
    else:
        retry = feedback
    user = "\n\n".join(p for p in (request, retry, final) if p)

    reply = deps.llm.chat("sql_author", system, user, history)
    calls = state.get("author_calls", 0) + 1
    budget = cfg.settings.budget.total_author_calls
    base = {"reply_raw": reply.text, "author_calls": calls, "validation": [], "static_checks": [], "runs": {},
            "periods": {}, "row_checks": [], "review": {}}
    try:
        queries, meta = parse_author(reply.text, outputs)
    except ParseError as exc:
        error = str(exc)
        attempt = {"n": calls, "queries": {}, "meta": {}, "parse_error": error, "feedback": feedback,
                   "validation": [check("P01", "all", FAIL, "the reply layout", error)], "static_checks": [],
                   "runs": {}, "row_checks": [], "review": {}}
        out = {**base, "queries": {}, "meta": {}, "parse_error": error, "attempt_open": True, "retry_feedback": retry,
               "attempts": [*state.get("attempts", []), attempt],
               "feedback": prompts.message("reformat", ERROR=error),
               "_summary": f"attempt {calls}: the reply could not be read ({error})", "_status": "fail"}
        if check_calls_spent({**state, "author_calls": calls}, deps):
            out.update(stop_reason="budget", _status="stop")
        return out

    key = normalized(queries)
    tried = state.get("tried", [])
    if key in tried:
        last = (state.get("attempts") or [{}])[-1]
        if not only_transient_errors(last, deps):
            return {**base, "attempt_open": False, "stop_reason": "repeated",
                    "_summary": f"attempt {calls} repeats earlier SQL: stopping", "_status": "stop"}
        log.info(f"attempt {calls} repeats the SQL that hit a temporary database error: running it again")
    else:
        tried = [*tried, key]
    for q in ordered(queries):
        log.sql(f"attempt {calls} · {q}", queries[q])
    attempt = {"n": calls, "queries": queries, "meta": meta, "feedback": feedback, "validation": [],
               "static_checks": [], "runs": {}, "row_checks": [], "review": {}}
    return {**base, "queries": queries, "meta": meta, "parse_error": "", "feedback": "", "retry_feedback": "",
            "tried": tried, "attempts": [*state.get("attempts", []), attempt],
            "attempt_open": True,
            "_summary": f"attempt {calls} of {budget}: " + ", ".join(f"{q} {len(queries[q]):,} chars"
                                                                   for q in ordered(queries))}
