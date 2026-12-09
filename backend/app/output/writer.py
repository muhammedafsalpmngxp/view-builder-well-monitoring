"""out/<run-id>/ (design 6): the best attempt's SQL files, meta.json for programs and report.md for people."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.checks.model import counts, line
from app.graph.nodes._common import all_checks, answer_queries, ordered, refused

FILES = {"chart": "chart.sql", "drilldown": "drilldown.sql", "sc_drilldown": "sc_drilldown.sql"}


def window_text(w: dict) -> str:
    """'fixed 2026-02-01 to 2026-10-31', 'back 6 months', ..."""
    if w.get("type") == "fixed":
        return f"fixed {w.get('start')} to {w.get('end')}"
    n, unit = (w.get("months"), "months") if w.get("months") is not None else (w.get("days"), "days")
    return f"{w.get('type')} {n} {unit}"


def _attempt_summary(a: dict) -> dict[str, Any]:
    review = a.get("review") or {}
    return {"n": a.get("n"), "parse_error": a.get("parse_error", ""), "checks": counts(all_checks(a)),
            "verdict": review.get("verdict", ""), "issues": len(review.get("issues", []))}


def meta(state: dict) -> dict[str, Any]:
    attempts = state.get("attempts", [])
    best = state.get("best", -1)
    chosen = attempts[best] if best >= 0 else {}
    return {"verified": bool(state.get("verified")), "run_id": state.get("run_id", ""),
            "request": state.get("request", ""), "area": state.get("area", ""),
            "stop_reason": state.get("stop_reason", ""), "error": state.get("error", ""),
            "spec": state.get("spec", {}), "author_meta": chosen.get("meta", {}),
            "best_attempt": chosen.get("n"), "author_calls": state.get("author_calls", 0),
            "checks": all_checks(chosen), "review": chosen.get("review", {}),
            "attempts": [_attempt_summary(a) for a in attempts], "usage": state.get("usage", {}),
            "files": [FILES[q] for q in ordered(answer_queries(chosen))]}


def _preview(res: dict, limit: int) -> str:
    if res.get("error"):
        return f"ERROR: {res['error']}\n"
    cols, rows = res.get("columns", []), res.get("rows", [])
    if not cols:
        return "(no columns)\n"
    esc = lambda v: ("" if v is None else str(v)).replace("|", "\\|").replace("\n", " ")  # noqa: E731
    out = ["| " + " | ".join(esc(c) for c in cols) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join(esc(v) for v in r) + " |" for r in rows[:limit]]
    more = res.get("total_rows", len(rows)) - min(limit, len(rows))
    return "\n".join(out) + (f"\n\n… {more:,} more rows" if more > 0 else "") + "\n"


def report(state: dict, rows: int = 10) -> str:
    m = meta(state)
    attempts = state.get("attempts", [])
    chosen = attempts[state["best"]] if state.get("best", -1) >= 0 else {}
    lines = [f"# {'VERIFIED' if m['verified'] else 'NOT VERIFIED'}: {m['request']}", "",
             f"- run: `{m['run_id']}` · subject: `{m['area']}` · stop: `{m['stop_reason']}`",
             f"- best attempt: {m['best_attempt'] or '-'} of {len(attempts)} · author calls: {m['author_calls']}"]
    if m["error"]:
        lines.append(f"- error: {m['error']}")
    if chosen.get("queries") and refused(chosen):
        lines.append("- the validator refused the SQL of every attempt that could be read: no SQL files were written")
    spec = m["spec"] or {}
    if spec:
        lines += ["", "## Spec", "", f"- kind: {spec.get('kind')} · period mode: {spec.get('periodMode') or '-'}",
                  "- measures: " + "; ".join(x.get("name", "") for x in spec.get("measures", [])),
                  f"- outputs: {', '.join(spec.get('outputs', []))}"]
        if spec.get("window"):
            lines.append(f"- window: {window_text(spec['window'])}")
        lines += [f"- {a}" for a in spec.get("assumptions", [])]
    for a in attempts:
        lines += ["", f"## Attempt {a.get('n')}" + ("  (chosen)" if a is chosen else ""), ""]
        if a.get("parse_error"):
            lines.append(f"The reply could not be read: {a['parse_error']}")
            continue
        c = counts(all_checks(a))
        lines.append(f"Checks: {c['PASS']} PASS, {c['WARN']} WARN, {c['FAIL']} FAIL")
        lines += [f"- {x['status']} {line(x)}" for x in all_checks(a) if x["status"] != "PASS"]
        review = a.get("review") or {}
        if review:
            lines.append(f"\nVerifier: **{review.get('verdict')}**")
            lines += [f"- {i['severity']} · {i['query']}: {i['text']}" + (f" (rules: {i['rule']})" if i.get("rule")
                                                                          else "") for i in review.get("issues", [])]
    runs = chosen.get("runs", {})
    if runs:
        lines += ["", "## Results of the chosen attempt"]
        for q in ordered(runs):
            for name, res in runs[q].items():
                lines += ["", f"### {q} @ {name} ({res.get('total_rows', 0):,} rows, {res.get('ms', 0):,} ms)", "",
                          _preview(res, rows)]
    if chosen.get("meta", {}).get("notes"):
        lines += ["", "## Author's notes", "", str(chosen["meta"]["notes"])]
    return "\n".join(lines).rstrip() + "\n"


def write(state: dict, folder: str | Path, rows: int = 10) -> str:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    attempts = state.get("attempts", [])
    chosen = attempts[state["best"]] if state.get("best", -1) >= 0 else {}
    for q, sql in answer_queries(chosen).items():           # SQL the validator refused is never written
        (folder / FILES[q]).write_text(sql.strip() + "\n", encoding="utf-8")
    (folder / "meta.json").write_text(json.dumps(meta(state), indent=2, ensure_ascii=False, default=str),
                                      encoding="utf-8")
    (folder / "report.md").write_text(report(state, rows), encoding="utf-8")
    return str(folder)
