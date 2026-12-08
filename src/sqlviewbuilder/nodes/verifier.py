"""verifier (LLM, design 8.8): judges the queries against the rules, the spec and the real rows. Fresh context, no
history. An unreadable reply gets one reformat; a second one counts as a fix with one high issue."""
from __future__ import annotations

from typing import Any

from sqlviewbuilder import log, prompts
from sqlviewbuilder.checks.model import line
from sqlviewbuilder.nodes.common import (SERIOUS, Deps, all_checks, dumps, ordered, queries_text, record,
                                         review_passed, send_back)
from sqlviewbuilder.output.parse import ParseError, parse_json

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
    review = None
    for _ in range(1 + cfg.settings.budget.verifier_reformat):
        reply = deps.llm.chat("verifier", system, user, history=history or None)
        try:
            review = _review(parse_json(reply.text))
            break
        except ParseError as exc:
            history += [("assistant", reply.text), ("user", prompts.message("reformat_json", ERROR=str(exc)))]
    if review is None:
        review = {"verdict": "fix", "issues": [{"severity": "high", "query": "all", "rule": "", "text": UNREADABLE}]}
    review["passed"] = review_passed(review)
    for i in review["issues"]:
        (log.warn if i["severity"] in SERIOUS else log.info)(f"verifier {i['severity']} · {i['query']}: {i['text']}")
    attempts = record(state, review=review)
    serious = sum(1 for i in review["issues"] if i["severity"] in SERIOUS)
    summary = f"{review['verdict']} · {len(review['issues'])} issue(s), {serious} high or medium"
    out = {"review": review, "attempts": attempts, "_summary": summary}
    if review["passed"]:
        out.update(stop_reason="verified")
    else:
        out.update(send_back(state, deps, attempts[-1], summary))
    return out
