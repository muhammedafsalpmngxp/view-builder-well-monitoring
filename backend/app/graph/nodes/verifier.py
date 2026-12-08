"""verifier (LLM, design 8.8): judges the queries against the rules, the spec and the real rows. Fresh context, no
history. An unreadable reply, or a "fix" that names no high or medium issue, is asked again (settings
budget.verifier_reformat); if there is still no usable verdict the run stops NOT VERIFIED without an author call."""
from __future__ import annotations

from typing import Any

from app import observability as log
from app.graph import prompts
from app.checks.model import line
from app.graph.nodes._common import (SERIOUS, Deps, all_checks, dumps, ordered, queries_text, record, review_passed, send_back)
from app.output.parse import ParseError, parse_json

UNREADABLE = "the verifier's reply could not be read"


def _table(res: dict, limit: int) -> str:
    if res.get("error"):
        return f"ERROR: {res['error']}"
    cols, rows = res.get("columns", []), res.get("rows", [])
    head = f"{res.get('total_rows', len(rows))} rows" + (f", the first {limit}:" if len(rows) > limit else ":")
    body = [" | ".join(cols)] + [" | ".join("" if v is None else str(v) for v in r) for r in rows[:limit]]
    return head + "\n" + "\n".join(body)


def results_text(runs: dict, review_settings) -> str:
    names = list(dict.fromkeys(n for q in runs.values() for n in q))
    out = []
    for name in names:
        out.append(f"## filter set: {name}")
        for q in ordered(runs):
            res = runs[q].get(name)
            if res is None:
                out.append(f"{q}: not run")
                continue
            limit = review_settings.chart_rows if q == "chart" else review_settings.drilldown_rows
            out.append(f"{q}: {_table(res, limit)}")
        out.append("")
    return "\n".join(out).strip()


def _review(raw: Any) -> dict:
    if not isinstance(raw, dict) or str(raw.get("verdict", "")).strip().lower() not in ("pass", "fix"):
        raise ParseError('the object needs "verdict": "pass" or "fix"')
    issues = []
    for i in raw.get("issues") or []:
        if not isinstance(i, dict):
            continue
        sev = str(i.get("severity", "")).strip().lower()
        issues.append({"severity": sev if sev in ("high", "medium", "low") else "high",
                       "query": str(i.get("query", "")), "rule": str(i.get("rule", "")), "text": str(i.get("text", ""))})
    return {"verdict": str(raw["verdict"]).strip().lower(), "issues": issues}


def run(state: dict, deps: Deps) -> dict:
    cfg = deps.cfg
    attempt = state["attempts"][-1]
    system = prompts.system("verifier", state["rules_text"])
    user = prompts.message("verifier_request", REQUEST=state["request"], SPEC=dumps(state["spec"]),
                           QUERIES=queries_text(state.get("queries", {})),
                           NOTES=str((state.get("meta") or {}).get("notes") or "(none)"),
                           CHECKS="\n".join(f"{c['status']} {line(c)}" for c in all_checks(attempt)),
                           RESULTS=results_text(state.get("runs", {}), cfg.settings.review))
    history: list[tuple[str, str]] = []
    review, unclear = None, None
    for _ in range(1 + cfg.settings.budget.verifier_reformat):
        reply = deps.llm.chat("verifier", system, user, history=history or None)
        try:
            got = _review(parse_json(reply.text))
        except ParseError as exc:
            history += [("assistant", reply.text), ("user", prompts.message("reformat_json", ERROR=str(exc)))]
            continue
        if got["verdict"] == "fix" and not any(i["severity"] in SERIOUS for i in got["issues"]):
            # a "fix" with nothing the author must change: ask again rather than spend an author call on it
            unclear = got
            history += [("assistant", reply.text), ("user", prompts.message("verifier_unclear"))]
            continue
        review = got
        break
    if review is None:
        # no usable verdict: the run stops NOT VERIFIED; the author is not called for a problem nobody named
        reason = "verifier_unclear" if unclear is not None else "verifier_unreadable"
        text = ('the verifier said "fix" but named no high or medium issue' if unclear is not None else UNREADABLE)
        review = {"verdict": "fix", "passed": False,
                  "issues": [*(unclear or {}).get("issues", []),
                             {"severity": "high", "query": "all", "rule": "", "text": text}]}
        log.warn(f"verifier: {text}")
        attempts = record(state, review=review)
        return {"review": review, "attempts": attempts, "stop_reason": reason, "error": text,
                "_summary": f"{text}: stopping, not verified", "_status": "stop"}
    review["passed"] = review_passed(review)
    for i in review["issues"]:
        (log.warn if i["severity"] in SERIOUS else log.info)(f"verifier {i['severity']} · {i['query']}: {i['text']}")
    attempts = record(state, review=review)
    serious = sum(1 for i in review["issues"] if i["severity"] in SERIOUS)
    summary = f"{review['verdict']} · {len(review['issues'])} issue(s), {serious} high or medium"
    # the issues stay open (sent with every retry) until the verifier judges the next attempt
    open_issues = [] if review["passed"] else [{**i, "attempt": attempt.get("n")} for i in review["issues"]
                                               if i["severity"] in SERIOUS]
    out = {"review": review, "attempts": attempts, "open_issues": open_issues, "_summary": summary}
    if review["passed"]:
        out.update(stop_reason="verified")
    else:
        out.update(send_back(state, deps, attempts[-1], summary, by="verifier"))
    return out
