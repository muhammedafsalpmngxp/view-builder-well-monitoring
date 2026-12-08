"""sql_author (LLM, design 8.3): writes the queries. Each call is one attempt under the budget; a reply that cannot
be read is an attempt too, and a reply that repeats earlier SQL ends the run."""
from __future__ import annotations

from app import observability as log
from app.graph import prompts
from app.checks.model import FAIL, check
from app.graph.nodes._common import Deps, area_of, dumps, normalized, ordered, spec_of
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
        user = f"{request}\n\n{final}"
        history = [("assistant", state.get("reply_raw", "")), ("user", feedback)]
    elif feedback:
        user = f"{request}\n\n{feedback}\n\n{final}"
    else:
        user = f"{request}\n\n{final}"

    reply = deps.llm.chat("sql_author", system, user, history)
    calls = state.get("author_calls", 0) + 1
    budget = cfg.settings.budget.max_author_calls
    base = {"reply_raw": reply.text, "author_calls": calls, "validation": [], "static_checks": [], "runs": {},
            "periods": {}, "row_checks": [], "review": {}}
    try:
        queries, meta = parse_author(reply.text, outputs)
    except ParseError as exc:
        error = str(exc)
        attempt = {"n": calls, "queries": {}, "meta": {}, "parse_error": error, "feedback": feedback,
                   "validation": [check("P01", "all", FAIL, "the reply layout", error)], "static_checks": [],
                   "runs": {}, "row_checks": [], "review": {}}
        out = {**base, "queries": {}, "meta": {}, "parse_error": error, "attempt_open": True,
               "attempts": [*state.get("attempts", []), attempt],
               "feedback": prompts.message("reformat", ERROR=error),
               "_summary": f"attempt {calls}: the reply could not be read ({error})", "_status": "fail"}
        if calls >= budget:
            out.update(stop_reason="budget", _status="stop")
        return out

    key = normalized(queries)
    if key in state.get("tried", []):
        return {**base, "attempt_open": False, "stop_reason": "repeated",
                "_summary": f"attempt {calls} repeats earlier SQL: stopping", "_status": "stop"}
    for q in ordered(queries):
        log.sql(f"attempt {calls} · {q}", queries[q])
    attempt = {"n": calls, "queries": queries, "meta": meta, "feedback": feedback, "validation": [],
               "static_checks": [], "runs": {}, "row_checks": [], "review": {}}
    return {**base, "queries": queries, "meta": meta, "parse_error": "", "feedback": "",
            "tried": [*state.get("tried", []), key], "attempts": [*state.get("attempts", []), attempt],
            "attempt_open": True,
            "_summary": f"attempt {calls} of {budget}: " + ", ".join(f"{q} {len(queries[q]):,} chars"
                                                                   for q in ordered(queries))}
