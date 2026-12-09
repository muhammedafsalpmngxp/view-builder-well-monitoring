"""The LangGraph pipeline (design 5 and 8.10).

router -> load_context -> planner -> sql_author -> validator -> sqlcheck -> executor -> rowcheck -> verifier
-> finalize.
Any problem goes back to sql_author while its budget allows (failed code checks and the verifier's "fix" each have
their own); any stop (``stop_reason``) goes to finalize.
"""
from __future__ import annotations

import time
from typing import Callable

from langgraph.graph import END, START, StateGraph

from app import observability as log
from app.llm import LlmError
from app.graph.nodes import (executor, finalize, load_context, planner, router, rowcheck, sql_author, sqlcheck,
                             validator, verifier)
from app.graph.nodes._common import Deps
from app.graph.state import BuildState

__all__ = ["Deps", "build_graph", "run_graph"]

NODES = {"router": router.run, "load_context": load_context.run, "planner": planner.run,
         "sql_author": sql_author.run, "validator": validator.run, "sqlcheck": sqlcheck.run,
         "executor": executor.run, "rowcheck": rowcheck.run, "verifier": verifier.run, "finalize": finalize.run}


def _wrap(name: str, fn: Callable, deps: Deps) -> Callable[[dict], dict]:
    def node(state: dict) -> dict:
        log.node_start(name)
        started = time.perf_counter()
        try:
            update = fn(state, deps)
        except LlmError as exc:
            update = {"stop_reason": "llm_error", "error": str(exc), "_summary": str(exc)[:300], "_status": "stop"}
        summary, status = update.pop("_summary", ""), update.pop("_status", "ok")
        log.node_end(name, int((time.perf_counter() - started) * 1000), summary, status)
        return update
    return node


def _go(src: str, dst: str, why: str) -> str:
    log.route(src, dst, why)
    return dst


def _router(src: str, nxt: str) -> Callable[[dict], str]:
    """Stop -> finalize; problems (feedback set) -> sql_author; otherwise the next node."""
    def route(state: dict) -> str:
        if state.get("stop_reason"):
            return _go(src, "finalize", state["stop_reason"])
        if src == "sql_author" and state.get("parse_error"):
            return _go(src, "sql_author", "the reply could not be read: reformat")
        if src != "sql_author" and state.get("feedback"):
            return _go(src, "sql_author", f"problems found: attempt {state.get('author_calls', 0) + 1}")
        return _go(src, nxt, "ok")
    return route


def build_graph(deps: Deps):
    g = StateGraph(BuildState)
    for name, fn in NODES.items():
        g.add_node(name, _wrap(name, fn, deps))
    g.add_edge(START, "router")
    chain = ["router", "load_context", "planner", "sql_author", "validator", "sqlcheck", "executor", "rowcheck",
             "verifier"]
    for src, nxt in zip(chain, chain[1:] + ["finalize"]):
        targets = {"finalize", nxt} | ({"sql_author"} if src not in ("router", "load_context", "planner") else set())
        g.add_conditional_edges(src, _router(src, nxt), {t: t for t in targets})
    g.add_edge("finalize", END)
    return g.compile()


def run_graph(deps: Deps, request: str, *, run_id: str = "", area_hint: str = "",
              outputs_limit: list[str] | None = None, no_run: bool = False) -> dict:
    state: BuildState = {"request": request, "run_id": run_id, "area_hint": area_hint or "",
                         "outputs_limit": list(outputs_limit or []), "no_run": bool(no_run), "author_calls": 0,
                         "verifier_repairs": 0, "open_issues": [], "tried": [], "attempts": [],
                         "attempt_open": False, "feedback": "", "retry_feedback": "", "parse_error": "",
                         "stop_reason": "", "error": ""}
    limit = 10 + 8 * deps.cfg.settings.budget.total_author_calls
    return build_graph(deps).invoke(state, {"recursion_limit": limit})
