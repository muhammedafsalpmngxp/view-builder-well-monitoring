"""The planner's spec and its code checks (design 8.2)."""
from __future__ import annotations

from app.graph.spec import check_spec


def _spec(**over):
    raw = {"title": "t", "kind": "trend", "measures": [{"name": "Actual - Issued (Nos)", "aggregate": "count_distinct"}],
           "tables": ["well.well_master"]}
    raw.update(over)
    return raw


def test_a_valid_trend_spec_is_normalized(cfg, flaf):
    spec, errors = check_spec(_spec(kind=" Trend ", outputs=["drilldown"]), flaf, cfg.settings)
    assert errors == []
    assert spec.kind == "trend"
    assert spec.periodMode == "monthly"
    assert spec.outputs == ["chart", "drilldown"]


def test_a_status_spec_has_no_period_mode(cfg, flaf):
    spec, errors = check_spec(_spec(kind="status", periodMode="monthly", categories=[" Overdue ", ""]), flaf,
                              cfg.settings)
    assert errors == [] and spec.periodMode == "" and spec.categories == ["Overdue"]


def test_not_an_object(cfg, flaf):
    assert check_spec(["x"], flaf, cfg.settings) == (None, ["The reply is not a JSON object."])


def test_missing_required_keys_are_named(cfg, flaf):
    spec, errors = check_spec({"title": "x"}, flaf, cfg.settings)
    assert spec is None and any(e.startswith("kind") for e in errors) and any(e.startswith("measures") for e in errors)


def test_every_rule_breach_is_reported(cfg, flaf):
    raw = _spec(kind="trend", periodMode="daily",
                measures=[{"name": "A", "aggregate": "median"}, {"name": "A"}, {"name": " "}],
                tables=["well.well_master", "dbo.users"], values={"lead_days": 60, "speed; DROP": 3},
                outputs=["chart", "drilldown", "sc_drilldown"])
    spec, errors = check_spec(raw, flaf, cfg.settings)
    assert spec is None
    text = " ".join(errors)
    for part in ("periodMode", "repeat: A", "needs a name", "aggregate must be", "dbo.users", "speed; DROP",
                 "sc_drilldown"):
        assert part in text, part
    assert "lead_days" not in text


def test_empty_measures(cfg, flaf):
    _spec_, errors = check_spec(_spec(measures=[]), flaf, cfg.settings)
    assert any("measures is empty" in e for e in errors)


def test_counted_measures(cfg, flaf):
    spec, _ = check_spec(_spec(measures=[{"name": "N", "aggregate": "count_distinct"},
                                          {"name": "Avg", "aggregate": "avg"}]), flaf, cfg.settings)
    assert spec.counted("n") and not spec.counted("Avg") and not spec.counted("missing")
def test_a_new_value_the_rules_call_for_is_accepted_but_not_a_dashboard_parameter(cfg, flaf):
    """The rules let a request add a value (for example @window_days, rules 7.11): only real names, never one of the
    dashboard parameters, whose defaults the rules fix."""
    spec, errors = check_spec(_spec(values={"lead_days": 60, "window_days": 30}), flaf, cfg.settings)
    assert errors == [] and spec.values == {"lead_days": 60, "window_days": 30}
    for bad in ("start_date", "as_of", "Cluster", "1st", "a-b"):
        _s, errors = check_spec(_spec(values={bad: 1}), flaf, cfg.settings)
        assert any(bad in e for e in errors), bad


# ── windows: a date range the request fixes instead of the dashboard range ───────────────────────────────────────

def test_a_fixed_calendar_window_is_kept(cfg, flaf):
    spec, errors = check_spec(_spec(window={"type": "fixed", "start": "2026-02-01", "end": "2026-10-31"}), flaf,
                              cfg.settings)
    assert errors == []
    assert (spec.window.type, spec.window.start, spec.window.end) == ("fixed", "2026-02-01", "2026-10-31")


def test_a_fixed_window_may_leave_out_the_year_or_end_at_the_as_of_date(cfg, flaf):
    for start, end in (("02-01", "10-31"), ("2026-03-01", "as_of"), ("as_of", "2027-03-31")):
        spec, errors = check_spec(_spec(window={"type": "fixed", "start": start, "end": end}), flaf, cfg.settings)
        assert errors == [], (start, end)


def test_a_relative_window_counts_months_or_days(cfg, flaf):
    for window in ({"type": "back", "months": 6}, {"type": "back", "days": 30}, {"type": "ahead", "months": 4}):
        spec, errors = check_spec(_spec(window=window), flaf, cfg.settings)
        assert errors == [] and spec.window.type == window["type"], window


def test_the_older_window_shape_is_read(cfg, flaf):
    spec, errors = check_spec(_spec(window={"anchor": "as_of", "direction": "Back", "months": 3}), flaf, cfg.settings)
    assert errors == [] and (spec.window.type, spec.window.months) == ("back", 3)


def test_no_window_is_none(cfg, flaf):
    for window in (None, {}):
        spec, errors = check_spec(_spec(window=window), flaf, cfg.settings)
        assert errors == [] and spec.window is None


def test_a_window_that_cannot_be_built_is_refused(cfg, flaf):
    bad = [
        {"type": "sideways", "months": 2},
        {"type": "back"},
        {"type": "back", "months": 0},
        {"type": "back", "months": 3, "days": 10},
        {"type": "fixed", "start": "2026-02-01"},
        {"type": "fixed", "start": "Feb 2026", "end": "2026-10-31"},
        {"type": "fixed", "start": "2026-02-30", "end": "2026-10-31"},
        {"type": "fixed", "start": "2026-11-01", "end": "2026-02-28"},
        {"type": "fixed", "start": "11-01", "end": "02-28"},
        {"type": "fixed", "start": "as_of", "end": "as_of"},
    ]
    for window in bad:
        spec, errors = check_spec(_spec(window=window), flaf, cfg.settings)
        assert spec is None and any(e.startswith("window") for e in errors), window


def test_a_fixed_window_uses_only_years_the_request_names(cfg, flaf):
    """'March to June' names no year: the spec writes 03-01 / 06-30 (the year of the as-of date), never a year the
    planner guessed, which would go stale next year."""
    window = {"type": "fixed", "start": "2026-03-01", "end": "2026-06-30"}
    spec, errors = check_spec(_spec(window=window), flaf, cfg.settings, request="FLAFs issued from March to June")
    assert spec is None and any("2026" in e and "MM-DD" in e for e in errors)
    for request in ("FLAFs issued from March 2026 to June 2026", "issued Mar-2026 to Jun-2026"):
        spec, errors = check_spec(_spec(window=window), flaf, cfg.settings, request=request)
        assert errors == [], request
    spec, errors = check_spec(_spec(window={"type": "fixed", "start": "03-01", "end": "06-30"}), flaf, cfg.settings,
                              request="FLAFs issued from March to June")
    assert errors == []
