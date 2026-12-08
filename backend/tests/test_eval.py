"""The golden evaluation set and its runner, on a fake build: loading, judging, the files it writes, the exit code.
The real runs (model and database) are what `python -m eval.run_eval` is for."""
from __future__ import annotations

import json
import re

import pytest

from app.runner import RunResult
from eval import run_eval
from eval.run_eval import GOLDEN, GoldenError, judge, load_golden


# ── the golden file ──────────────────────────────────────────────────────────────────────────────────────────────

def test_the_golden_file_loads_with_unique_ids_and_valid_kinds(cfg):
    items = load_golden(GOLDEN)
    assert len(items) >= 12
    assert len({i["id"] for i in items}) == len(items)
    kinds = {i["expect"].get("kind") for i in items}
    assert kinds == {"trend", "status", "tile"}
    for i in items:
        mode = i["expect"].get("periodMode")
        assert mode is None or mode in cfg.settings.periods.modes


def test_the_golden_requests_name_no_chart_number_or_template():
    for i in load_golden(GOLDEN):
        assert not re.search(r"\bchart\s*[A-Z0-9]\b|\btemplate\b|\b[A-E]-(chart|drill)\b", i["request"], re.I), i["id"]


def test_a_bad_golden_file_is_refused(tmp_path):
    path = tmp_path / "g.jsonl"
    path.write_text('{"id": "a", "request": "x"}\n{"id": "a", "request": "y"}\n', encoding="utf-8")
    with pytest.raises(GoldenError, match="repeats"):
        load_golden(path)
    path.write_text('{"id": "a"}\n', encoding="utf-8")
    with pytest.raises(GoldenError, match="request"):
        load_golden(path)
    path.write_text("# a comment\n\nnot json\n", encoding="utf-8")
    with pytest.raises(GoldenError, match="line 3"):
        load_golden(path)


# ── judging one result ───────────────────────────────────────────────────────────────────────────────────────────

ITEM = {"id": "status", "request": "FLAF status of the wells",
        "expect": {"kind": "status", "categories": ["Overdue", "Upcoming"]}}


def result(verified=True, stop="verified", spec=None, **state):
    base = {"spec": spec if spec is not None else {"kind": "status", "categories": ["Upcoming", "Overdue"]},
            "attempts": [{"n": 1, "validation": [], "static_checks": [], "row_checks": [],
                          "review": {"verdict": "pass" if verified else "fix", "issues": []}}],
            "best": 0, "author_calls": 1, "verifier_repairs": 0,
            "usage": {"planner": {"input_tokens": 10, "output_tokens": 2}, "sql_author": {"input_tokens": 30,
                                                                                         "output_tokens": 9}}}
    return RunResult(run_id="r1", out_dir="out/r1", verified=verified, stop_reason=stop, state={**base, **state})


def test_a_verified_run_that_matches_the_expectations_passes():
    row = judge(ITEM, result(), seconds=2.5, no_run=False)
    assert row["status"] == "PASS" and row["problems"] == []
    assert (row["tokens_in"], row["tokens_out"], row["author_calls"]) == (40, 11, 1)


def test_a_wrong_kind_fails_even_when_verified():
    row = judge(ITEM, result(spec={"kind": "trend", "categories": []}), seconds=1, no_run=False)
    assert row["status"] == "FAIL" and any("kind" in p for p in row["problems"])


def test_a_run_that_is_not_verified_fails_with_its_failed_checks():
    res = result(verified=False, stop="budget")
    res.state["attempts"][0]["row_checks"] = [{"id": "R05", "status": "FAIL"}, {"id": "R06", "status": "WARN"}]
    row = judge(ITEM, res, seconds=1, no_run=False)
    assert row["status"] == "FAIL" and row["failed_checks"] == ["R05"] and "budget" in row["problems"][0]


def test_without_running_a_clean_static_stop_passes():
    row = judge(ITEM, result(verified=False, stop="no_run"), seconds=1, no_run=True)
    assert row["status"] == "PASS"


# ── the whole run ────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_runner_writes_results_and_a_summary_and_keeps_going_after_an_error(cfg, tmp_path):
    golden = tmp_path / "golden.jsonl"
    golden.write_text("\n".join(json.dumps(i) for i in [
        ITEM, {"id": "boom", "request": "FLAF by month", "expect": {"kind": "trend"}}]), encoding="utf-8")
    seen = []

    def fake_build(request, **kw):
        seen.append((request, kw))
        if request == "FLAF by month":
            raise RuntimeError("the model is down")
        return result()

    code = run_eval.main(["--golden", str(golden), "--out", str(tmp_path / "ev")], build_fn=fake_build)
    assert code == 1                                                   # one item failed
    assert [r for r, _ in seen] == ["FLAF status of the wells", "FLAF by month"]
    assert seen[0][1]["no_run"] is False
    results = json.loads((tmp_path / "ev" / "results.json").read_text(encoding="utf-8"))
    assert [(r["id"], r["status"]) for r in results["items"]] == [("status", "PASS"), ("boom", "FAIL")]
    assert "the model is down" in results["items"][1]["error"]
    assert results["passed"] == 1 and results["total"] == 2
    summary = (tmp_path / "ev" / "summary.md").read_text(encoding="utf-8")
    assert "1 of 2 passed" in summary and "| boom | FAIL |" in summary


def test_only_and_no_run_are_passed_through(tmp_path):
    golden = tmp_path / "golden.jsonl"
    golden.write_text("\n".join(json.dumps({**ITEM, "id": n}) for n in ("a", "b", "c")), encoding="utf-8")
    seen = []

    def fake_build(request, **kw):
        seen.append(kw)
        return result(verified=False, stop="no_run")

    code = run_eval.main(["--golden", str(golden), "--out", str(tmp_path / "ev"), "--only", "a,c", "--no-run"],
                         build_fn=fake_build)
    assert code == 0 and len(seen) == 2 and all(kw["no_run"] for kw in seen)


def test_an_unknown_only_id_is_an_error(tmp_path):
    golden = tmp_path / "golden.jsonl"
    golden.write_text(json.dumps(ITEM), encoding="utf-8")
    assert run_eval.main(["--golden", str(golden), "--out", str(tmp_path / "ev"), "--only", "nope"],
                         build_fn=lambda *a, **k: result()) == 2
