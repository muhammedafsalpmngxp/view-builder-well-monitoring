"""Golden evaluation: every request in eval/golden.jsonl through the whole pipeline (real model, real database), with
a readout to compare after any prompt, rules or settings change.

Usage (from backend/):
    python -m eval.run_eval                          all requests
    python -m eval.run_eval --only status-of-wells,issued-monthly
    python -m eval.run_eval --no-run                 stop after the static checks: the model only, no database

An item PASSES when the run is VERIFIED (with --no-run: it reached the no-run stop with no failed check) and the
planner's spec matches the item's "expect" (kind, periodMode, cumulative, categories as a set). It does not compare
SQL text: correct SQL has many forms, and the code checks and the verifier already judge it.

Writes out/eval-<time>/results.json and summary.md (each run's own files stay in out/<run-id>/).
Exit code: 0 all passed, 1 some failed, 2 bad arguments or golden file.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable

GOLDEN = Path(__file__).resolve().parent / "golden.jsonl"


class GoldenError(ValueError):
    """The golden file cannot be used."""


def load_golden(path: Path | str) -> list[dict[str, Any]]:
    """The items, in file order. Blank lines and lines starting with # are skipped."""
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise GoldenError(f"{path}: line {n} is not JSON ({exc.msg})") from None
        if not isinstance(item, dict) or not str(item.get("id", "")).strip() or not str(item.get("request", "")).strip():
            raise GoldenError(f"{path}: line {n} needs an \"id\" and a \"request\"")
        if item["id"] in seen:
            raise GoldenError(f"{path}: id '{item['id']}' repeats (line {n})")
        seen.add(item["id"])
        item.setdefault("expect", {})
        items.append(item)
    return items


def _expect_problems(expect: dict[str, Any], spec: dict[str, Any]) -> list[str]:
    problems = []
    for key, want in expect.items():
        have = spec.get(key)
        if key == "categories":
            if {str(c).strip().lower() for c in have or []} != {str(c).strip().lower() for c in want}:
                problems.append(f"categories: expected {sorted(want)}, got {sorted(have or [])}")
        elif isinstance(want, bool):
            if bool(have) != want:
                problems.append(f"{key}: expected {want}, got {have}")
        elif str(have or "").strip().lower() != str(want).strip().lower():
            problems.append(f"{key}: expected '{want}', got '{have or ''}'")
    return problems


def judge(item: dict[str, Any], res: Any, seconds: float, no_run: bool) -> dict[str, Any]:
    """One row of the readout for one item's RunResult."""
    state = res.state or {}
    attempts = state.get("attempts") or []
    best = state.get("best", -1)
    chosen = attempts[best] if 0 <= best < len(attempts) else {}
    checks = [*chosen.get("validation", []), *chosen.get("static_checks", []), *chosen.get("row_checks", [])]
    failed = sorted({c.get("id", "") for c in checks if c.get("status") == "FAIL"})
    review = chosen.get("review") or {}
    usage = state.get("usage") or {}
    problems = _expect_problems(item.get("expect", {}), state.get("spec") or {})
    if no_run:
        ok = res.stop_reason == "no_run" and not failed
        if not ok:
            problems.insert(0, f"stopped: {res.stop_reason}" + (f" ({res.error})" if res.error else ""))
    else:
        ok = bool(res.verified)
        if not ok:
            problems.insert(0, f"NOT VERIFIED, stop: {res.stop_reason}" + (f" ({res.error})" if res.error else ""))
    return {
        "id": item["id"], "status": "PASS" if ok and not problems else "FAIL", "request": item["request"],
        "verified": bool(res.verified), "stop_reason": res.stop_reason, "kind": (state.get("spec") or {}).get("kind"),
        "author_calls": state.get("author_calls", 0), "verifier_repairs": state.get("verifier_repairs", 0),
        "failed_checks": failed, "verifier": review.get("verdict", ""),
        "tokens_in": sum(int(u.get("input_tokens", 0)) for u in usage.values()),
        "tokens_out": sum(int(u.get("output_tokens", 0)) for u in usage.values()),
        "seconds": round(seconds, 1), "out_dir": res.out_dir, "problems": problems, "error": "",
    }


def _crashed(item: dict[str, Any], exc: Exception, seconds: float) -> dict[str, Any]:
    return {"id": item["id"], "status": "FAIL", "request": item["request"], "verified": False, "stop_reason": "error",
            "kind": None, "author_calls": 0, "verifier_repairs": 0, "failed_checks": [], "verifier": "",
            "tokens_in": 0, "tokens_out": 0, "seconds": round(seconds, 1), "out_dir": "",
            "problems": ["the run raised an error"], "error": f"{type(exc).__name__}: {exc}"}


def summary_md(rows: list[dict[str, Any]], no_run: bool) -> str:
    passed = sum(r["status"] == "PASS" for r in rows)
    lines = [f"# Golden evaluation: {passed} of {len(rows)} passed" + (" (--no-run)" if no_run else ""), "",
             "| id | status | stop | kind | author calls | failed checks | tokens in/out | s | problems |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        problems = "; ".join(r["problems"] + ([r["error"]] if r["error"] else [])).replace("|", "/")
        lines.append(f"| {r['id']} | {r['status']} | {r['stop_reason']} | {r['kind'] or ''} | {r['author_calls']} | "
                     f"{', '.join(r['failed_checks'])} | {r['tokens_in']:,}/{r['tokens_out']:,} | {r['seconds']} | "
                     f"{problems} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None, build_fn: Callable[..., Any] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m eval.run_eval", description="Run the golden FLAF requests.")
    p.add_argument("--golden", default=str(GOLDEN), help="the golden file (default: eval/golden.jsonl)")
    p.add_argument("--only", default="", help="comma-separated ids to run")
    p.add_argument("--no-run", action="store_true", help="stop after the static checks: no database")
    p.add_argument("--out", default="", help="the folder for results.json and summary.md")
    a = p.parse_args(argv)

    try:
        items = load_golden(a.golden)
    except (GoldenError, OSError) as exc:
        print(f"golden file: {exc}", file=sys.stderr)
        return 2
    if a.only:
        wanted = [s.strip() for s in a.only.split(",") if s.strip()]
        unknown = sorted(set(wanted) - {i["id"] for i in items})
        if unknown:
            print(f"unknown ids: {', '.join(unknown)}", file=sys.stderr)
            return 2
        items = [i for i in items if i["id"] in wanted]

    if build_fn is None:
        from app.runner import build as build_fn
    if a.out:
        out = Path(a.out)
    else:
        from app.config import get_config
        cfg = get_config()
        out = cfg.path(cfg.settings.output.get("dir", "out"), f"eval-{time.strftime('%Y%m%d-%H%M%S')}")

    rows = []
    for n, item in enumerate(items, start=1):
        print(f"[{n}/{len(items)}] {item['id']}: {item['request']}", flush=True)
        started = time.perf_counter()
        try:
            res = build_fn(item["request"], area=item.get("area", ""), no_run=a.no_run)
            row = judge(item, res, time.perf_counter() - started, a.no_run)
        except Exception as exc:  # noqa: BLE001 - one broken item must not stop the others
            row = _crashed(item, exc, time.perf_counter() - started)
        rows.append(row)
        print(f"    {row['status']} · stop {row['stop_reason']} · {row['seconds']} s"
              + (f" · {'; '.join(row['problems'])}" if row["problems"] else ""), flush=True)

    out.mkdir(parents=True, exist_ok=True)
    passed = sum(r["status"] == "PASS" for r in rows)
    (out / "results.json").write_text(json.dumps({"passed": passed, "total": len(rows), "no_run": a.no_run,
                                                  "golden": str(a.golden), "items": rows}, indent=2,
                                                 ensure_ascii=False), encoding="utf-8")
    (out / "summary.md").write_text(summary_md(rows, a.no_run), encoding="utf-8")
    print(f"\n{passed} of {len(rows)} passed · {out}")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):        # a model's reply can hold characters the Windows console lacks
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
