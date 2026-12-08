"""The planner's spec and its code checks (design 8.2)."""
from __future__ import annotations

from sqlviewbuilder.spec import check_spec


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
                tables=["well.well_master", "dbo.users"], values={"lead_days": 60, "speed": 3},
                outputs=["chart", "drilldown", "sc_drilldown"])
    spec, errors = check_spec(raw, flaf, cfg.settings)
    assert spec is None
    text = " ".join(errors)
    for part in ("periodMode", "repeat: A", "needs a name", "aggregate must be", "dbo.users", "speed",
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
