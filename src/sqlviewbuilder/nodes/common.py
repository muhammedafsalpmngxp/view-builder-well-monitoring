"""What every node shares: the services a run uses (``Deps``), the attempt record, and the way problems go back to
the author under the one budget (design 8.10)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from sqlviewbuilder import prompts, rules
from sqlviewbuilder.cache.context import CacheData
from sqlviewbuilder.checks.model import fails, line, warns
from sqlviewbuilder.config import Config
from sqlviewbuilder.db.connection import QueryResult
from sqlviewbuilder.output.parse import MARKERS, marker
from sqlviewbuilder.spec import Spec

SERIOUS = ("high", "medium")


@dataclass
class Deps:
    """The services a run uses. Tests pass fakes; ``runner`` passes the real ones."""
    cfg: Config
    llm: Any                                            # .chat(agent, system, user, history=None) -> Reply
    run_sql: Callable[[str, int], QueryResult]          # runs one script that already passed the validator
    load_cache: Callable[[rules.Area], CacheData]
    write: Callable[[dict], str] | None = None          # writes out/<run-id>/, returns the folder


def area_of(state: dict) -> rules.Area:
    return rules.area(state["area"])


def spec_of(state: dict) -> Spec:
    return Spec.model_validate(state["spec"])


def ordered(queries: dict[str, str]) -> list[str]:
    """The query names in the house order: chart, drilldown, sc_drilldown."""
    return [q for q in MARKERS if q in queries]


def normalized(queries: dict[str, str]) -> str:
    """The queries joined, whitespace and case normalized: two attempts with the same text are a repeat."""
    return "\n".join(re.sub(r"\s+", " ", queries[q]).strip().lower() for q in ordered(queries))


def all_checks(attempt: dict) -> list[dict]:
    return [*attempt.get("validation", []), *attempt.get("static_checks", []), *attempt.get("row_checks", [])]


def review_passed(review: dict) -> bool:
    """A verifier pass counts only with no high or medium issue (design 8.8)."""
    return review.get("verdict") == "pass" and not any(i.get("severity") in SERIOUS for i in review.get("issues", []))


def record(state: dict, **fields: Any) -> list[dict]:
    """The attempts list with the open attempt (the last one) updated."""
    attempts = [dict(a) for a in state.get("attempts", [])]
    if attempts and state.get("attempt_open"):
        attempts[-1].update(fields)
    return attempts


def queries_text(queries: dict[str, str]) -> str:
    return "\n".join(f"{marker(MARKERS[q])}\n{queries[q].strip()}" for q in ordered(queries))


def _issue_line(i: dict) -> str:
    rule = f" (rules: {i['rule']})" if i.get("rule") else ""
    return f"[verifier {i.get('severity', '')}] {i.get('query', '')}: {i.get('text', '')}{rule}"


def send_back(state: dict, deps: Deps, attempt: dict, summary: str) -> dict:
    """The update when an attempt has problems (FAILs, or a verifier that did not pass): the retry message for the
    author, or the budget stop when the author may not be called again."""
    checks = all_checks(attempt)
    issues = (attempt.get("review") or {}).get("issues", [])
    problems = [line(c) for c in fails(checks)] + [_issue_line(i) for i in issues if i.get("severity") in SERIOUS]
    warnings = [line(c) for c in warns(checks)] + [_issue_line(i) for i in issues
                                                    if i.get("severity") not in SERIOUS]
    budget = deps.cfg.settings.budget.max_author_calls
    calls = state.get("author_calls", 0)
    feedback = prompts.message("author_retry", ATTEMPT=calls + 1, MAX=budget,
                               PROBLEMS="\n".join(f"- {p}" for p in problems) or "- (none)",
                               WARNINGS="\n".join(f"- {w}" for w in warnings) or "- (none)",
                               PREVIOUS=queries_text(attempt.get("queries", {})))
    out: dict[str, Any] = {"feedback": feedback, "_summary": summary, "_status": "fail"}
    if calls >= budget:
        out.update(stop_reason="budget", _summary=f"{summary}; the budget of {budget} author calls is spent",
                   _status="stop")
    return out


def dumps(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)
