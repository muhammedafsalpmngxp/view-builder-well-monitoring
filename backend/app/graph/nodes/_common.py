"""What every node shares: the services a run uses (``Deps``), the attempt record, and the way problems go back to
the author under its budgets (design 8.10): one for failed code checks, one for the verifier's "fix"."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from app import rules
from app.graph import prompts
from app.cache.context import CacheData
from app.checks.model import FAIL, fails, line, warns
from app.config import Config
from app.db.connection import QueryResult
from app.output.parse import MARKERS, marker
from app.graph.spec import Spec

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


def refused(attempt: dict) -> bool:
    """Whether the validator refused the attempt's SQL (or the reply could not be read)."""
    return any(c.get("status") == FAIL for c in attempt.get("validation", []))


def answer_queries(attempt: dict) -> dict[str, str]:
    """The SQL that may be handed out as the answer: none when the validator refused it."""
    return {} if refused(attempt) else dict(attempt.get("queries") or {})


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


def open_issue_lines(state: dict, attempt: dict) -> list[str]:
    """The last verifier's serious issues, when this attempt never reached the verifier: the author must still fix
    them. An attempt the verifier judged carries its own review instead."""
    if attempt.get("review"):
        return []
    return [_issue_line(i) + f" (still open from attempt {i.get('attempt', '?')})"
            for i in state.get("open_issues") or []]


def only_transient_errors(attempt: dict, deps: Deps) -> bool:
    """Whether everything that went wrong with the attempt was a temporary database error (settings
    limits.transient_db_errors): then sending the same SQL again is a fair retry, not a loop."""
    words = [w.lower() for w in deps.cfg.settings.limits.transient_db_errors if w.strip()]
    failed = fails(all_checks(attempt))
    review = attempt.get("review") or {}
    if not words or not failed or review.get("issues") or review.get("verdict") == "fix":
        return False
    return all(c.get("id") == "R01" and any(w in str(c.get("detail", "")).lower() for w in words) for c in failed)


def check_calls_spent(state: dict, deps: Deps) -> bool:
    """Whether the calls for the first attempt and the repairs after failed code checks are used up. The calls made
    for the verifier's "fix" do not count here: they have their own budget."""
    calls = state.get("author_calls", 0) - state.get("verifier_repairs", 0)
    return calls >= deps.cfg.settings.budget.max_author_calls


def send_back(state: dict, deps: Deps, attempt: dict, summary: str, by: str = "checks") -> dict:
    """The update when an attempt has problems: the retry message for the author, or the budget stop when the author
    may not be called again.

    ``by`` says whose budget the next call uses: "checks" (a failed code check) or "verifier" (the verifier's "fix").
    The two are separate, so failed checks early in a run cannot leave the verifier without a repair."""
    checks = all_checks(attempt)
    issues = (attempt.get("review") or {}).get("issues", [])
    problems = ([line(c) for c in fails(checks)] + [_issue_line(i) for i in issues if i.get("severity") in SERIOUS]
                + open_issue_lines(state, attempt))
    warnings = [line(c) for c in warns(checks)] + [_issue_line(i) for i in issues
                                                    if i.get("severity") not in SERIOUS]
    budget = deps.cfg.settings.budget
    calls = state.get("author_calls", 0)
    repairs = state.get("verifier_repairs", 0)
    feedback = prompts.message("author_retry", ATTEMPT=calls + 1, MAX=budget.total_author_calls,
                               PROBLEMS="\n".join(f"- {p}" for p in problems) or "- (none)",
                               WARNINGS="\n".join(f"- {w}" for w in warnings) or "- (none)",
                               PREVIOUS=queries_text(attempt.get("queries", {})))
    out: dict[str, Any] = {"feedback": feedback, "_summary": summary, "_status": "fail"}
    if by == "verifier":
        spent = repairs >= budget.max_verifier_repairs
        what = f"the {budget.max_verifier_repairs} repairs for the verifier are spent"
        if not spent:
            out["verifier_repairs"] = repairs + 1
    else:
        spent = check_calls_spent(state, deps)
        what = f"the {budget.max_author_calls} author calls for failed checks are spent"
    if spent:
        out.update(stop_reason="budget", _summary=f"{summary}; {what}", _status="stop")
    return out


def dumps(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)
