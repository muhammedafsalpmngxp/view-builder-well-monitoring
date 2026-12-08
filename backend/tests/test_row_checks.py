"""R01-R15 (design 8.7) on scripted results."""
from __future__ import annotations

import copy

import pytest

from app.checks import rows as R
from app.checks.rows import RowCtx, run_rows
from app.graph.spec import check_spec

PLAN, ACTUAL = "Plan - Issued (Nos)", "Actual - Issued (Nos)"


def res(columns, rows, *, sets=1, ms=10, error="", truncated=False, total=None):
    return {"columns": columns, "rows": rows, "total_rows": len(rows) if total is None else total,
            "result_sets": sets, "ms": ms, "error": error, "truncated": truncated}


def trend_runs():
    return {
        "chart": {"default": res(["Parameter", PLAN, ACTUAL], [["Jan 2026", 0, 2], ["Feb 2026", 0, 1]])},
        "drilldown": {"default": res(["Period", "Parameter", "PDO Well ID"],
                                     [["Jan 2026", ACTUAL, "W1"], ["Jan 2026", ACTUAL, "W2"],
                                      ["Feb 2026", ACTUAL, "W3"]])},
    }


@pytest.fixture
def trend_spec(cfg, flaf):
    spec, errors = check_spec({"kind": "trend", "measures": [{"name": PLAN, "aggregate": "zero"},
                                                             {"name": ACTUAL, "aggregate": "count_distinct"}]},
                              flaf, cfg.settings)
    assert errors == []
    return spec


def ctx_for(cfg, spec, runs, periods=None, clusters=0):
    return RowCtx(spec=spec, settings=cfg.settings, runs=runs,
                  periods=periods if periods is not None else {"default": ["Jan 2026", "Feb 2026"]},
                  cluster_count=clusters)


def by_id(checks, id_):
    return [c for c in checks if c["id"] == id_]


def statuses(checks, id_):
    return {c["status"] for c in by_id(checks, id_)}


def test_a_consistent_trend_passes_every_check(cfg, trend_spec):
    checks = run_rows(ctx_for(cfg, trend_spec, trend_runs()))
    assert [c for c in checks if c["status"] != "PASS"] == []
    assert {c["id"] for c in checks} >= {"R01", "R02", "R03", "R04", "R05", "R06", "R07", "R08", "R09", "R10"}


def test_r01_an_error_fails_and_a_slow_run_warns(cfg, trend_spec):
    runs = trend_runs()
    runs["drilldown"]["default"] = res([], [], sets=0, error="Invalid column name 'x'.")
    runs["chart"]["default"]["ms"] = (cfg.settings.limits.slow_seconds + 1) * 1000
    checks = run_rows(ctx_for(cfg, trend_spec, runs))
    assert [(c["query"], c["status"]) for c in by_id(checks, "R01")] == [("chart", "WARN"), ("drilldown", "FAIL")]


def test_r02_two_result_sets(cfg, trend_spec):
    runs = trend_runs()
    runs["chart"]["default"]["result_sets"] = 2
    assert statuses(run_rows(ctx_for(cfg, trend_spec, runs)), "R02") == {"FAIL", "PASS"}


def test_r03_r04_a_chart_without_parameter_first_and_series_out_of_order(cfg, trend_spec):
    runs = trend_runs()
    runs["chart"]["default"] = res(["Parameter", ACTUAL, PLAN], [["Jan 2026", 2, 0], ["Feb 2026", 1, 0]])
    checks = run_rows(ctx_for(cfg, trend_spec, runs))
    assert statuses(checks, "R03") == {"PASS"} and statuses(checks, "R04") == {"FAIL"}
    runs["chart"]["default"] = res(["Label", PLAN, ACTUAL], [["Jan 2026", 0, 2]])
    assert statuses(run_rows(ctx_for(cfg, trend_spec, runs)), "R03") == {"FAIL"}


def test_r05_a_missing_period(cfg, trend_spec):
    checks = run_rows(ctx_for(cfg, trend_spec, trend_runs(), periods={"default": ["Jan 2026", "Feb 2026", "Mar 2026"]}))
    [r05] = by_id(checks, "R05")
    assert r05["status"] == "FAIL" and "missing Mar 2026" in r05["detail"]


def test_r06_every_value_zero_warns(cfg, trend_spec):
    runs = trend_runs()
    runs["chart"]["default"] = res(["Parameter", PLAN, ACTUAL], [["Jan 2026", 0, 0], ["Feb 2026", 0, 0]])
    runs["drilldown"]["default"] = res(["Period", "Parameter", "PDO Well ID"], [])
    assert statuses(run_rows(ctx_for(cfg, trend_spec, runs)), "R06") == {"WARN"}


def test_r07_r08_drilldown_labels_that_are_not_in_the_chart(cfg, trend_spec):
    runs = trend_runs()
    runs["drilldown"]["default"]["rows"][0] = ["Mar 2026", "Actual - Other", "W1"]
    checks = run_rows(ctx_for(cfg, trend_spec, runs))
    assert statuses(checks, "R07") == {"FAIL"} and statuses(checks, "R08") == {"FAIL"}


def test_r09_drilldown_rows_must_equal_the_counted_value(cfg, trend_spec):
    runs = trend_runs()
    runs["drilldown"]["default"]["rows"].pop()          # Feb has 1 in the chart, 0 rows now
    [r09] = by_id(run_rows(ctx_for(cfg, trend_spec, runs)), "R09")
    assert r09["status"] == "FAIL" and "Feb 2026 / Actual - Issued (Nos): chart 1, drilldown 0 rows" in r09["detail"]


def test_r09_skips_measures_that_are_not_counts(cfg, flaf):
    spec, _ = check_spec({"kind": "trend", "measures": [{"name": PLAN, "aggregate": "zero"},
                                                         {"name": ACTUAL, "aggregate": "avg"}]}, flaf, cfg.settings)
    runs = trend_runs()
    runs["drilldown"]["default"]["rows"].pop()
    assert statuses(run_rows(ctx_for(cfg, spec, runs)), "R09") == {"PASS"}


def test_r10_repeated_rows_and_r15_a_cut_drilldown(cfg, trend_spec):
    runs = trend_runs()
    runs["drilldown"]["default"]["rows"].append(["Feb 2026", ACTUAL, "W3"])
    checks = run_rows(ctx_for(cfg, trend_spec, runs))
    assert statuses(checks, "R10") == {"WARN"} and statuses(checks, "R09") == {"FAIL"}
    runs["drilldown"]["default"].update(truncated=True, total_rows=50001)
    checks = run_rows(ctx_for(cfg, trend_spec, runs))
    assert statuses(checks, "R15") == {"WARN"} and not by_id(checks, "R09")


def test_status_chart_columns_categories_and_counts(cfg, flaf):
    spec, _ = check_spec({"kind": "status", "measures": [{"name": "Value"}], "categories": ["Overdue", "Upcoming"]},
                         flaf, cfg.settings)
    runs = {"chart": {"default": res(["Category", "Value"], [["Overdue", 2], ["Upcoming", 1]])},
            "drilldown": {"default": res(["Parameter", "PDO Well ID"],
                                         [["Overdue", "W1"], ["Overdue", "W2"], ["Upcoming", "W3"]])}}
    assert [c for c in run_rows(ctx_for(cfg, spec, runs, periods={})) if c["status"] != "PASS"] == []
    runs["chart"]["default"]["rows"].reverse()
    checks = run_rows(ctx_for(cfg, spec, runs, periods={}))
    assert statuses(checks, "R04") == {"FAIL"}
    runs["chart"]["default"]["columns"] = ["Category", "Value", "Extra"]
    assert statuses(run_rows(ctx_for(cfg, spec, runs, periods={})), "R03") == {"FAIL"}


def test_tile_is_one_row_of_the_spec_figures(cfg, flaf):
    spec, _ = check_spec({"kind": "tile", "measures": [{"name": "Avg (Days)", "aggregate": "avg"}]}, flaf, cfg.settings)
    runs = {"chart": {"default": res(["Avg (Days)"], [[12.5], [3.0]])}}
    assert statuses(run_rows(ctx_for(cfg, spec, runs, periods={})), "R03") == {"FAIL"}


def test_r11_r12_the_atnm_vs_sc_split(cfg, trend_spec):
    runs = trend_runs()
    sc_cols = ["Period", "Parameter", "Company Type", ACTUAL]
    good = [["Jan 2026", ACTUAL, "Subcontractor", 1], ["Jan 2026", ACTUAL, "ATNM", 1],
            ["Feb 2026", ACTUAL, "Subcontractor", 0], ["Feb 2026", ACTUAL, "ATNM", 1]]
    runs["sc_drilldown"] = {"default": res(sc_cols, copy.deepcopy(good))}
    checks = run_rows(ctx_for(cfg, trend_spec, runs))
    assert statuses(checks, "R11") == {"PASS"} and statuses(checks, "R12") == {"PASS"}

    swapped = [good[1], good[0], good[2], good[3]]
    runs["sc_drilldown"] = {"default": res(sc_cols, swapped)}
    assert statuses(run_rows(ctx_for(cfg, trend_spec, runs)), "R11") == {"FAIL"}

    wrong_sum = copy.deepcopy(good)
    wrong_sum[3][3] = 5
    runs["sc_drilldown"] = {"default": res(sc_cols, wrong_sum)}
    [r12] = by_id(run_rows(ctx_for(cfg, trend_spec, runs)), "R12")
    assert r12["status"] == "FAIL" and "Feb 2026" in r12["detail"]


def test_r13_a_cluster_run_above_the_unfiltered_run_warns(cfg, trend_spec):
    runs = trend_runs()
    runs["chart"]["one_cluster"] = res(["Parameter", PLAN, ACTUAL], [["Jan 2026", 0, 3], ["Feb 2026", 0, 1]])
    [r13] = by_id(run_rows(ctx_for(cfg, trend_spec, runs, clusters=4)), "R13")
    assert r13["status"] == "WARN" and "Jan 2026" in r13["detail"]


def test_r13_a_cluster_filter_with_no_effect_warns_only_with_several_clusters(cfg, trend_spec):
    runs = trend_runs()
    runs["chart"]["one_cluster"] = copy.deepcopy(runs["chart"]["default"])
    assert statuses(run_rows(ctx_for(cfg, trend_spec, runs, clusters=4)), "R13") == {"WARN"}
    assert statuses(run_rows(ctx_for(cfg, trend_spec, runs, clusters=1)), "R13") == {"PASS"}


def test_r14_a_total_above_the_sum_of_the_periods_warns(cfg, trend_spec):
    runs = trend_runs()
    runs["chart"]["total"] = res(["Parameter", PLAN, ACTUAL], [["Total", 0, 4]])
    assert statuses(run_rows(ctx_for(cfg, trend_spec, runs)), "R14") == {"WARN"}
    runs["chart"]["total"] = res(["Parameter", PLAN, ACTUAL], [["Total", 0, 3]])
    assert statuses(run_rows(ctx_for(cfg, trend_spec, runs)), "R14") == {"PASS"}


def test_a_row_check_that_crashes_is_a_fail(cfg, trend_spec, monkeypatch):
    def broken(_ctx):
        raise KeyError("rows")

    monkeypatch.setattr(R, "r01_r02", broken)
    checks = run_rows(ctx_for(cfg, trend_spec, trend_runs()))
    assert by_id(checks, "R00")[0]["status"] == "FAIL"


# ── bug fixes 2026-12-08 (review) ───────────────────────────────────────────────────────────────────────────────

def test_r09_a_chart_value_that_is_not_a_number_fails(cfg, trend_spec):
    runs = trend_runs()
    runs["chart"]["default"]["rows"][0][2] = "two"
    [r09] = by_id(run_rows(ctx_for(cfg, trend_spec, runs)), "R09")
    assert r09["status"] == "FAIL" and "not a number" in r09["detail"]


def test_r13_an_empty_one_cluster_run_proves_nothing_and_warns(cfg, trend_spec):
    runs = trend_runs()
    runs["chart"]["one_cluster"] = res(["Parameter", PLAN, ACTUAL], [["Jan 2026", 0, 0], ["Feb 2026", 0, 0]])
    [r13] = by_id(run_rows(ctx_for(cfg, trend_spec, runs, clusters=4)), "R13")
    assert r13["status"] == "WARN" and "no data" in r13["detail"]


def test_r05_periods_that_could_not_be_read_are_reported_not_skipped(cfg, trend_spec):
    checks = run_rows(ctx_for(cfg, trend_spec, trend_runs(), periods={"default": None}))
    [r05] = by_id(checks, "R05")
    assert r05["status"] == "WARN" and "not checked" in r05["detail"]
