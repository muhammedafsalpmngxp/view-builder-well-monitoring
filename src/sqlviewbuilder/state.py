"""The graph state (design 7). Plain data only, so a run serializes as it is."""
from __future__ import annotations

from typing import Any, TypedDict


class BuildState(TypedDict, total=False):
    # input
    request: str
    run_id: str
    area_hint: str                  # --area, or ""
    outputs_limit: list[str]        # --outputs, or []
    no_run: bool

    # load_context
    area: str                       # "flaf"
    rules_text: str                 # the area's rules files, joined
    schema_block: str               # the cache slice for the area's tables, with values (sql_author)
    schema_names: str               # the same, names only (planner)
    known_corpus: str               # lower-cased text the known-values check searches
    test_runs: list[dict]           # the filter sets, {CLUSTER} filled from the cache: {name, for, set}
    tables_ok: list[str]            # the area's tables the cache knows (the validator's table list)
    cluster_count: int              # distinct cluster names in the cache (R13)

    # planner
    spec: dict                      # see design 8.2
    planner_error: str

    # sql_author
    reply_raw: str
    queries: dict[str, str]         # {"chart": ..., "drilldown": ..., "sc_drilldown": ...}
    meta: dict                      # the author's META block
    author_calls: int
    tried: list[str]                # normalized SQL of earlier attempts, to catch repeats
    parse_error: str                # the last reply could not be read: the next call asks for a reformat

    # checks (each a list of check dicts: id, query, status PASS|WARN|FAIL, title, detail, run)
    validation: list[dict]
    static_checks: list[dict]
    runs: dict                      # {query: {test_run: {columns, rows, total_rows, result_sets, error, ms, ...}}}
    periods: dict                   # {test_run: fn_GetPeriods labels, or None when they could not be read}
    row_checks: list[dict]
    review: dict                    # {"verdict": "pass|fix", "issues": [...]}

    # loop
    feedback: str                   # the message sent back to the author
    attempts: list[dict]            # every attempt: queries, meta, checks, runs, review
    attempt_open: bool              # attempts[-1] is still being checked (sql_author opens it, finalize closes it)
    stop_reason: str                # verified | budget | repeated | planner_failed | no_rules | no_run | unsafe
    #                                 | llm_error | db_error
    error: str                      # the message that goes with a stop that is not a check result

    # finalize
    best: int                       # index into attempts, -1 when there is none
    verified: bool
    out_dir: str
    usage: dict[str, Any]           # LLM usage per agent
