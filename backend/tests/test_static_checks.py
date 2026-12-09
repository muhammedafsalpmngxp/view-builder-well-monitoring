"""S01-S14 (design 8.5): the FLAF templates pass, and each check fails on the one change it exists to catch."""
from __future__ import annotations

import pytest

from app import rules
from app.checks import static
from app.checks.static import run_static
from app.graph.spec import check_spec

from conftest import good_sql

A = ["Plan - Total Nos of FLAF's issued less than 90 days prior to scheduled 'Rig on Location'",
     "Actual - Total Nos of FLAF's issued less than 90 days prior to scheduled 'Rig on Location'"]
PENDING = ["Plan - Nos of FLAF's pending to be issued having scheduled 'Rig on Location' less than 90 days away",
           "Actual - Nos of FLAF's pending to be issued having scheduled 'Rig on Location' less than 90 days away"]
STATUS_C = ["Upcoming", "Issued After Rig On", "Issued Delayed", "Issued On Time", "Overdue", "Due Today"]
STATUS_D = ["Plan - As per PDO rig Sequence (Nos)", "Actual - Issued (Nos)",
            "Backlogs (-) / Extra (+) Against Rig-Sequence (Nos)"]

# template: (chart, drilldown, kind, measure names, categories, the non-PASS checks expected as (id, query, status))
TEMPLATES = {
    "A": ("A-chart", "A-drill", "trend", A, [], []),
    "B": ("B-chart", "B-drill", "trend",
          ["FLAF Pending, Critical (Nos)", "FLAF Pending, Non Critical (Nos)", "Actual No of FLAF (Nos)"], [], []),
    "C": ("C-chart", "C-drill", "status", ["Value"], STATUS_C, []),
    # the D drilldown leaves out the chart's Counts CTE, which it does not need: a warning, by design
    "D": ("D-chart", "D-drill", "status", ["Value"], STATUS_D, [("S10", "drilldown", "WARN")]),
    "E": ("E-chart", "E-drill", "tile", ["Average FLAF Lead Time (Days)", "FLAF On-Time Issue (%)"], [], []),
    "A-window": ("A-window-chart", None, "trend", PENDING, [], []),
    "Bands": ("Bands-chart", None, "status", ["Value"], [], []),
    "D-lookahead": ("D-lookahead-chart", None, "status", ["Value"], STATUS_D, []),
    "Engineering": ("Engineering-chart", None, "trend",
                    ["Plan - FLAFs pending for review & action > 10 days from receipt of FLAF from client",
                     "Actual - FLAFs pending for review & action > 10 days from receipt of FLAF from client"], [], []),
    "Issued": ("Issued-chart", None, "trend", ["Actual - Issued (Nos)"], [], []),
    "Pending": ("Pending-chart", None, "trend", PENDING, [], []),
    "Snapshot": ("Snapshot-chart", None, "trend", ["Pending FLAFs at Period End (Nos)"], [], []),
}


@pytest.fixture
def corpus(flaf):
    return rules.rules_text(flaf).lower()


def make_spec(cfg, flaf, kind, names, categories=()):
    spec, errors = check_spec({"kind": kind, "measures": [{"name": n} for n in names],
                               "categories": list(categories)}, flaf, cfg.settings)
    assert errors == []
    return spec


def run(cfg, flaf, corpus, queries, kind="trend", names=A, categories=()):
    return run_static(queries, make_spec(cfg, flaf, kind, names, categories), flaf, cfg.settings, corpus)


def results(checks, id_):
    return [c for c in checks if c["id"] == id_]


def status(checks, id_, query="chart"):
    found = [c["status"] for c in checks if c["id"] == id_ and c["query"] == query]
    assert found, f"{id_} did not run on {query}"
    return found[0]


def mutate(sql: str, old: str, new: str) -> str:
    assert sql.count(old) == 1, f"{old!r} occurs {sql.count(old)} times"
    return sql.replace(old, new)


@pytest.mark.parametrize("name", TEMPLATES)
def test_every_flaf_template_passes(name, cfg, flaf, corpus):
    chart, drill, kind, names, categories, expected = TEMPLATES[name]
    queries = {"chart": good_sql(f"{chart}.sql")}
    if drill:
        queries["drilldown"] = good_sql(f"{drill}.sql")
    checks = run(cfg, flaf, corpus, queries, kind, names, categories)
    assert [(c["id"], c["query"], c["status"]) for c in checks if c["status"] != "PASS"] == expected


# ── each check catches its own break (on the Template A pair) ───────────────────────────────────────────────────

@pytest.fixture
def chart():
    return good_sql("A-chart.sql")


@pytest.fixture
def drill():
    return good_sql("A-drill.sql")


def test_s01_a_missing_parameter(cfg, flaf, corpus, chart):
    sql = mutate(chart, "DECLARE @plant      NVARCHAR(500) = NULL;", "")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S01") == "FAIL"


def test_s01_a_parameter_with_another_type(cfg, flaf, corpus, chart):
    sql = mutate(chart, "DECLARE @cluster    NVARCHAR(500) = NULL;", "DECLARE @cluster    NVARCHAR(100) = NULL;")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S01") == "FAIL"


def test_s01_a_parameter_split_over_two_lines(cfg, flaf, corpus, chart):
    sql = mutate(chart, "DECLARE @cluster    NVARCHAR(500) = NULL;", "DECLARE @cluster    NVARCHAR(500)\n= NULL;")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S01") == "FAIL"


def test_s01_a_status_query_with_mode(cfg, flaf, corpus):
    sql = mutate(good_sql("C-chart.sql"), "SET NOCOUNT ON;", "SET NOCOUNT ON;\nDECLARE @mode VARCHAR(10) = 'monthly';")
    checks = run(cfg, flaf, corpus, {"chart": sql}, "status", ["Value"], STATUS_C)
    assert status(checks, "S01") == "FAIL"


def test_s02_a_fixed_date_default(cfg, flaf, corpus, chart):
    sql = mutate(chart, "= DATEFROMPARTS(YEAR(GETDATE()), 1, 1);", "= '2026-01-01';")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S02") == "FAIL"


def test_s03_another_as_of(cfg, flaf, corpus, chart):
    old = "DECLARE @as_of     DATE = CASE WHEN @end_date < CAST(GETDATE() AS DATE) THEN @end_date ELSE CAST(GETDATE() AS DATE) END;"
    sql = mutate(chart, old, "DECLARE @as_of DATE = CAST(GETDATE() AS DATE);")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S03") == "FAIL"


def test_s04_a_business_value_declared_twice(cfg, flaf, corpus, chart):
    sql = mutate(chart, "DECLARE @lead_days INT  = 90;", "DECLARE @lead_days INT  = 90;\nDECLARE @lead_days INT = 60;")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S04") == "FAIL"


def test_s04_a_business_value_never_declared(cfg, flaf, corpus, chart):
    sql = mutate(chart, "DECLARE @lead_days INT  = 90;", "")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S04") == "FAIL"


def test_s05_a_trend_query_for_a_status_spec(cfg, flaf, corpus, chart):
    checks = run(cfg, flaf, corpus, {"chart": chart}, "status", ["Value"])
    assert status(checks, "S05") == "FAIL"


def test_s06_no_maxrecursion(cfg, flaf, corpus, chart):
    sql = mutate(chart, "OPTION (MAXRECURSION 0);", ";")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S06") == "FAIL"


def test_s07_a_well_id_cast_to_a_number(cfg, flaf, corpus, chart):
    sql = mutate(chart, "CAST(w.[well_id] AS VARCHAR(100))", "CAST(w.[well_id] AS BIGINT)")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S07") == "FAIL"


def test_s07_a_well_id_compared_with_a_number(cfg, flaf, corpus, chart):
    sql = mutate(chart, "WHERE 1 = 1", "WHERE w.[well_id] = 5")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S07") == "FAIL"


def test_s08_no_cluster_filter(cfg, flaf, corpus, chart):
    sql = mutate(chart, "STRING_SPLIT(@cluster, N',')", "STRING_SPLIT(N'x', N',')")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S08") == "FAIL"


def test_s09_a_text_date_cast_without_try_cast(cfg, flaf, corpus, chart):
    sql = mutate(chart, "TRY_CAST(w.[ex_rig_on_date]  AS DATE)", "CAST(w.[ex_rig_on_date] AS DATE)")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S09") == "WARN"


def test_s09_try_cast_around_a_trimmed_text_date_is_fine(cfg, flaf, corpus, chart):
    sql = mutate(chart, "TRY_CAST(w.[ex_rig_on_date]  AS DATE)",
                 "TRY_CAST(NULLIF(LTRIM(RTRIM(w.[ex_rig_on_date])), '') AS DATE)")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S09") == "PASS"


def test_s10_a_shared_cte_that_differs(cfg, flaf, corpus, chart, drill):
    sql = mutate(drill, "WHERE [lead_time_days] <  @lead_days", "WHERE [lead_time_days] <= @lead_days")
    assert status(run(cfg, flaf, corpus, {"chart": chart, "drilldown": sql}), "S10", "drilldown") == "FAIL"


def test_s11_an_invented_filter_value(cfg, flaf, corpus, chart):
    sql = mutate(chart, "WHERE 1 = 1", "WHERE cl.[cluster_name] = N'Ghost Cluster'")
    checks = run(cfg, flaf, corpus, {"chart": sql})
    assert status(checks, "S11") == "FAIL" and "Ghost Cluster" in results(checks, "S11")[0]["detail"]


def test_s11_a_new_category_name_is_allowed_only_as_a_label_the_spec_names(cfg, flaf, corpus):
    sql = good_sql("C-chart.sql").replace("N'Overdue'", "N'Overdue Wells'")
    renamed = [c if c != "Overdue" else "Overdue Wells" for c in STATUS_C]
    assert status(run(cfg, flaf, corpus, {"chart": sql}, "status", ["Value"], renamed), "S11") == "PASS"
    assert status(run(cfg, flaf, corpus, {"chart": sql}, "status", ["Value"], STATUS_C), "S11") == "FAIL"


def test_s12_series_names_that_differ_from_the_spec(cfg, flaf, corpus, chart):
    checks = run(cfg, flaf, corpus, {"chart": chart}, names=[A[0], "Actual - Something Else"])
    assert status(checks, "S12") == "FAIL"


def test_s12_a_spec_category_missing_from_the_chart(cfg, flaf, corpus):
    checks = run(cfg, flaf, corpus, {"chart": good_sql("C-chart.sql")}, "status", ["Value"], STATUS_C + ["Cancelled"])
    assert status(checks, "S12") == "FAIL"


def test_s13_wrong_leading_drilldown_columns(cfg, flaf, corpus, chart, drill):
    sql = mutate(drill, "AS [Period],", "AS [Period Label],")
    assert status(run(cfg, flaf, corpus, {"chart": chart, "drilldown": sql}), "S13", "drilldown") == "FAIL"


def test_s14_a_trend_chart_that_does_not_start_with_parameter(cfg, flaf, corpus, chart):
    sql = mutate(chart, "AS [Parameter],", "AS [Label],")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S14") == "FAIL"


def test_a_check_that_crashes_is_a_fail(cfg, flaf, corpus, chart, monkeypatch):
    def s99_broken(_queries, _ctx):
        raise RuntimeError("boom")

    monkeypatch.setattr(static, "ALL", [s99_broken])
    [only] = run(cfg, flaf, corpus, {"chart": chart})
    assert only["status"] == "FAIL" and "boom" in only["detail"]


# ── bug fixes 2026-12-08 (review) ───────────────────────────────────────────────────────────────────────────────

def test_s11_an_invented_filter_value_hidden_in_a_declare(cfg, flaf, corpus, chart):
    """A text value moved into a DECLARE and then used in a condition is still a filter value: it must be known."""
    sql = mutate(chart, "DECLARE @lead_days INT  = 90;",
                 "DECLARE @lead_days INT  = 90;\nDECLARE @ghost NVARCHAR(50) = N'Ghost Cluster';")
    sql = mutate(sql, "WHERE 1 = 1", "WHERE cl.[cluster_name] = @ghost")
    checks = run(cfg, flaf, corpus, {"chart": sql})
    assert status(checks, "S11") == "FAIL" and "Ghost Cluster" in results(checks, "S11")[0]["detail"]


def test_s11_the_dashboard_parameter_defaults_are_not_text_values(cfg, flaf, corpus, chart):
    """@mode = 'monthly' and the other parameter defaults are judged by S01/S02, not by S11."""
    sql = mutate(chart, "DECLARE @mode       VARCHAR(10)   = 'monthly';", "DECLARE @mode       VARCHAR(10)   = 'mnthly';")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S11") == "PASS"


def test_s01_reads_the_mode_parameter_name_from_the_settings(cfg, flaf, corpus, monkeypatch):
    sql = mutate(good_sql("C-chart.sql"), "SET NOCOUNT ON;", "SET NOCOUNT ON;\nDECLARE @period_mode VARCHAR(10) = 'monthly';")
    assert status(run(cfg, flaf, corpus, {"chart": sql}, "status", ["Value"], STATUS_C), "S01") == "PASS"
    monkeypatch.setattr(cfg.settings.periods, "mode_parameter", "period_mode")
    assert status(run(cfg, flaf, corpus, {"chart": sql}, "status", ["Value"], STATUS_C), "S01") == "FAIL"


def test_s06_a_trend_chart_must_read_the_periods_function(cfg, flaf, corpus, chart):
    sql = mutate(chart, "FROM [AlTasnimBI].[dbo].[fn_GetPeriods](@start_date, @end_date, @mode)",
                 "FROM (SELECT 1 AS [seq], @start_date AS [period_start], @end_date AS [period_end], N'x' AS [period_label]) f")
    checks = run(cfg, flaf, corpus, {"chart": sql})
    assert status(checks, "S06") == "FAIL" and "fn_GetPeriods" in results(checks, "S06")[0]["detail"]



def test_s04_a_new_value_of_the_spec_is_checked_like_the_rules_values(cfg, flaf, corpus, chart):
    spec = make_spec(cfg, flaf, "trend", A, ())
    spec.values = {"window_days": 30}
    sql = mutate(chart, "DECLARE @lead_days INT  = 90;",
                 "DECLARE @lead_days INT  = 90;\nDECLARE @window_days INT = 30;\nDECLARE @window_days INT = 31;")
    checks = run_static({"chart": sql}, spec, flaf, cfg.settings, corpus)
    assert status(checks, "S04") == "FAIL" and "@window_days" in results(checks, "S04")[0]["detail"]


# ── S02 parameter defaults and S15 windows: a date range the request names is a window, never a default ─────────

def test_s02_a_request_range_hidden_in_a_parameter_default(cfg, flaf, corpus, chart):
    """DATEFROMPARTS(YEAR(GETDATE()), 2, 1) is a fixed month in disguise: the rules' defaults must stay."""
    sql = mutate(chart, "= DATEFROMPARTS(YEAR(GETDATE()), 1, 1);", "= DATEFROMPARTS(YEAR(GETDATE()), 2, 1);")
    checks = run(cfg, flaf, corpus, {"chart": sql})
    assert status(checks, "S02") == "FAIL" and "@start_date" in results(checks, "S02")[0]["detail"]


def test_s02_the_rules_defaults_pass_whatever_the_spacing(cfg, flaf, corpus, chart):
    sql = mutate(chart, "= DATEFROMPARTS(YEAR(GETDATE()), 1, 1);", "= datefromparts( year( getdate() ),1,1 );")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S02") == "PASS"


def window_spec(cfg, flaf, window):
    spec, errors = check_spec({"kind": "trend", "measures": [{"name": n} for n in PENDING], "window": window},
                              flaf, cfg.settings)
    assert errors == []
    return spec


FIXED = ("DECLARE @window_start DATE = '2026-02-01';\n"
         "DECLARE @window_end DATE = '2026-10-31';")
AHEAD = ("DECLARE @window_start DATE = @as_of;\n"
         "DECLARE @window_end DATE = DATEADD(MONTH, @lookahead_months, @as_of);")


def test_s15_does_not_run_without_a_window(cfg, flaf, corpus, chart):
    assert results(run(cfg, flaf, corpus, {"chart": chart}), "S15") == []


def test_s15_a_relative_window_is_declared_and_used(cfg, flaf, corpus):
    spec = window_spec(cfg, flaf, {"type": "ahead", "months": 4})
    checks = run_static({"chart": good_sql("A-window-chart.sql")}, spec, flaf, cfg.settings, corpus)
    assert status(checks, "S15") == "PASS"


def test_s15_a_fixed_window_with_the_spec_dates(cfg, flaf, corpus):
    spec = window_spec(cfg, flaf, {"type": "fixed", "start": "2026-02-01", "end": "2026-10-31"})
    sql = mutate(good_sql("A-window-chart.sql"), AHEAD, FIXED)
    checks = run_static({"chart": sql}, spec, flaf, cfg.settings, corpus)
    assert status(checks, "S15") == "PASS"
    assert [c for c in checks if c["status"] != "PASS"] == []


def test_s15_a_fixed_window_with_other_dates(cfg, flaf, corpus):
    spec = window_spec(cfg, flaf, {"type": "fixed", "start": "2026-02-01", "end": "2026-11-30"})
    sql = mutate(good_sql("A-window-chart.sql"), AHEAD, FIXED)
    checks = run_static({"chart": sql}, spec, flaf, cfg.settings, corpus)
    assert status(checks, "S15") == "FAIL" and "2026-11-30" in results(checks, "S15")[0]["detail"]


def test_s15_a_window_that_is_not_built(cfg, flaf, corpus, chart):
    """The request's range went nowhere: the query reads only the dashboard range."""
    spec = window_spec(cfg, flaf, {"type": "fixed", "start": "2026-02-01", "end": "2026-10-31"})
    checks = run_static({"chart": chart}, spec, flaf, cfg.settings, corpus)
    assert status(checks, "S15") == "FAIL" and "@window_start" in results(checks, "S15")[0]["detail"]


def test_s15_a_window_declared_but_never_used(cfg, flaf, corpus, chart):
    spec = window_spec(cfg, flaf, {"type": "fixed", "start": "2026-02-01", "end": "2026-10-31"})
    sql = mutate(chart, "DECLARE @lead_days INT  = 90;", "DECLARE @lead_days INT  = 90;\n" + FIXED)
    checks = run_static({"chart": sql}, spec, flaf, cfg.settings, corpus)
    assert status(checks, "S15") == "FAIL" and "never used" in results(checks, "S15")[0]["detail"]


def test_s15_a_month_without_a_year_is_in_the_year_of_the_as_of_date(cfg, flaf, corpus):
    spec = window_spec(cfg, flaf, {"type": "fixed", "start": "02-01", "end": "10-31"})
    good = ("DECLARE @window_start DATE = DATEFROMPARTS(YEAR(@as_of), 2, 1);\n"
            "DECLARE @window_end DATE = EOMONTH(DATEFROMPARTS(YEAR(@as_of), 10, 1));")
    sql = mutate(good_sql("A-window-chart.sql"), AHEAD, good)
    assert status(run_static({"chart": sql}, spec, flaf, cfg.settings, corpus), "S15") == "PASS"
    sql = mutate(good_sql("A-window-chart.sql"), AHEAD, FIXED)
    assert status(run_static({"chart": sql}, spec, flaf, cfg.settings, corpus), "S15") == "FAIL"


def test_s15_a_window_up_to_the_as_of_date(cfg, flaf, corpus):
    spec = window_spec(cfg, flaf, {"type": "fixed", "start": "2026-03-01", "end": "as_of"})
    good = "DECLARE @window_start DATE = '2026-03-01';\nDECLARE @window_end DATE = @as_of;"
    sql = mutate(good_sql("A-window-chart.sql"), AHEAD, good)
    assert status(run_static({"chart": sql}, spec, flaf, cfg.settings, corpus), "S15") == "PASS"


def test_s03_today_read_outside_the_parameters_and_as_of(cfg, flaf, corpus, chart):
    """A second 'today' (a made-up @window_as_of) escapes the dashboard's as-of date: today is read only in the
    parameter defaults and in @as_of."""
    sql = mutate(chart, "DECLARE @lead_days INT  = 90;",
                 "DECLARE @lead_days INT  = 90;\n"
                 "DECLARE @window_as_of DATE = CAST(SYSDATETIME() AS DATE);")
    checks = run(cfg, flaf, corpus, {"chart": sql})
    assert status(checks, "S03") == "FAIL" and "SYSDATETIME" in results(checks, "S03")[0]["detail"]
    sql = mutate(chart, "DECLARE @lead_days INT  = 90;",
                 "DECLARE @lead_days INT  = 90;\nDECLARE @cut DATE = CAST(GETDATE() AS DATE);")
    assert status(run(cfg, flaf, corpus, {"chart": sql}), "S03") == "FAIL"
