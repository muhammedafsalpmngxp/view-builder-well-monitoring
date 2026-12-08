"""The graph (design 5, 8, 8.10) on a fake model and a fake database: every arrow, the one budget, the repeat stop,
the executor's order and its last safety check, and the best-attempt choice."""
from __future__ import annotations

import json

import pytest

from sqlviewbuilder import log
from sqlviewbuilder.cache.context import CacheData
from sqlviewbuilder.config import TestRun as FilterSet
from sqlviewbuilder.db.connection import QueryResult
from sqlviewbuilder.graph import Deps, run_graph
from sqlviewbuilder.llm import LlmError, Reply
from sqlviewbuilder.nodes.finalize import pick_best
from sqlviewbuilder.output.parse import marker

from conftest import FakeDb, good_sql

STATUS_C = ["Upcoming", "Issued After Rig On", "Issued Delayed", "Issued On Time", "Overdue", "Due Today"]
A = ["Plan - Total Nos of FLAF's issued less than 90 days prior to scheduled 'Rig on Location'",
     "Actual - Total Nos of FLAF's issued less than 90 days prior to scheduled 'Rig on Location'"]
C_DRILL_COLS = ["Parameter", "Plant Code", "Plant Description", "PDO Well ID", "Well Name (after Spud)", "Well Type",
                "Scheduled Rig On Date", "Planned FLAF Date", "Actual FLAF Date", "Lead Time (Days)", "FLAF Status"]
A_DRILL_COLS = ["Period", "Parameter", "Plant Code", "Plant Description", "PDO Well ID", "Well Name (after Spud)",
                "Well Type", "Scheduled Rig On Date", "Planned FLAF Date", "Actual FLAF Date", "Lead Time (Days)"]
REQUEST = "FLAF status of the wells"
PASS = json.dumps({"verdict": "pass", "issues": []})


class FakeLlm:
    """Answers each agent from its own script; an Exception in a script is raised. Records every call."""

    def __init__(self, **script):
        self.script = {agent: list(items) for agent, items in script.items()}
        self.calls: list[tuple[str, str, str, list]] = []
        self.usage: dict = {}

    def chat(self, agent, system, user, history=None):
        self.calls.append((agent, system, user, list(history or [])))
        item = self.script[agent].pop(0)
        if isinstance(item, Exception):
            raise item
        return Reply(text=item, model="fake", ms=1, usage={})

    def agents(self):
        return [c[0] for c in self.calls]


def flaf_cache(flaf, clusters=(("North", 10), ("South", 7))):
    tables = {t.lower(): {"object": "TABLE", "columns": [], "fks": []} for t in flaf.tables}
    profiles = {"ref.cluster": {"cluster_name": {"values": [list(c) for c in clusters], "distinct": len(clusters)}}}
    return CacheData(structure={"tables": tables, "functions": []}, profiles=profiles)


def c_spec(**over):
    spec = {"kind": "status", "chartType": "pie", "measures": [{"name": "Value"}], "categories": STATUS_C,
            "outputs": ["chart", "drilldown"], "tables": ["well.well_master"], "assumptions": []}
    return json.dumps({**spec, **over})


def a_spec():
    return json.dumps({"kind": "trend", "periodMode": "monthly", "measures": [{"name": n} for n in A],
                       "outputs": ["chart", "drilldown"]})


def reply(chart, drill, notes=""):
    return (f"{marker('CHART_SQL')}\n{chart}\n{marker('DRILLDOWN_SQL')}\n{drill}\n{marker('META')}\n"
            + json.dumps({"xField": "Category", "yFields": ["Value"], "chartType": "pie", "notes": notes}))


C_CHART, C_DRILL = good_sql("C-chart.sql"), good_sql("C-drill.sql")
GOOD = reply(C_CHART, C_DRILL)


def unsafe(n=1):
    """The C chart reading a table the subject's rules do not name: the validator refuses it."""
    return reply(C_CHART.replace("[AlTasnimBI].[well].[well_master]", f"[AlTasnimBI].[dbo].[secret_{n}]", 1), C_DRILL)


def c_db(chart_rows=None):
    """The C chart: one Upcoming well, which the drilldown lists."""
    rows = chart_rows or [[c, 1 if c == "Upcoming" else 0] for c in STATUS_C]
    drill = [["Upcoming", "P1", "Plant 1", "W-1", "Well 1", "Oil", "2026-03-01", "2025-12-01", None, None,
              "Upcoming"]]
    return (FakeDb().add("[FLAF Status]", C_DRILL_COLS, drill)
            .add("AS [Category]", ["Category", "Value"], rows))


def deps(cfg, flaf, llm, db, **over):
    base = dict(cfg=cfg, llm=llm, run_sql=db, load_cache=lambda area: flaf_cache(flaf))
    return Deps(**{**base, **over})


@pytest.fixture
def events():
    seen: list[dict] = []
    with log.sink(seen.append):
        yield seen


def routes(events):
    return [(e["src"], e["dst"]) for e in events if e["kind"] == "route"]


def nodes_run(events):
    return [e["node"] for e in events if e["kind"] == "node_start"]


# ── the straight path ────────────────────────────────────────────────────────────────────────────────────────────

def test_good_queries_are_verified_in_one_attempt(cfg, flaf, events):
    llm, db = FakeLlm(planner=[c_spec()], sql_author=[GOOD], verifier=[PASS]), c_db()
    state = run_graph(deps(cfg, flaf, llm, db), REQUEST)
    assert state["stop_reason"] == "verified" and state["verified"] is True
    assert state["author_calls"] == 1 and len(state["attempts"]) == 1 and state["best"] == 0
    assert nodes_run(events) == ["load_context", "planner", "sql_author", "validator", "sqlcheck", "executor",
                                 "rowcheck", "verifier", "finalize"]
    assert llm.agents() == ["planner", "sql_author", "verifier"]
    # the chart under every status filter set, then the drilldown under the same sets
    assert sorted(state["runs"]["chart"]) == ["default", "last_year", "one_cluster"]
    assert sorted(state["runs"]["drilldown"]) == ["default", "last_year", "one_cluster"]
    assert state["attempt_open"] is False


def test_the_author_gets_the_schema_spec_parameters_test_runs_and_layout(cfg, flaf):
    llm = FakeLlm(planner=[c_spec()], sql_author=[GOOD], verifier=[PASS])
    run_graph(deps(cfg, flaf, llm, c_db()), REQUEST)
    _agent, system, user, history = llm.calls[1]
    assert "BUSINESS RULES" in system and history == []
    assert "[AlTasnimBI].[well].[well_master]" in user               # the schema block
    assert '"Upcoming"' in user                                       # the spec
    assert "DECLARE @cluster NVARCHAR(500)" in user and "@mode" not in user.split("THE QUERIES WILL BE RUN")[0]
    assert "one_cluster: @cluster = N'North'" in user                 # test runs, filled from the cache
    assert marker("CHART_SQL") in user and marker("META") in user     # the layout
    assert "total:" not in user                                       # the total set is for trends only


# ── load_context and planner ─────────────────────────────────────────────────────────────────────────────────────

def test_a_request_without_a_subject_stops_before_any_model_call(cfg, flaf, events):
    llm = FakeLlm()
    state = run_graph(deps(cfg, flaf, llm, FakeDb()), "show me something nice")
    assert state["stop_reason"] == "no_rules" and state["verified"] is False
    assert routes(events) == [("load_context", "finalize")]
    assert llm.calls == [] and "flaf" in state["error"]


def test_the_planner_gets_one_retry_then_the_run_stops(cfg, flaf, events):
    llm = FakeLlm(planner=["not json", json.dumps({"kind": "pie", "measures": []})])
    state = run_graph(deps(cfg, flaf, llm, FakeDb()), REQUEST)
    assert state["stop_reason"] == "planner_failed" and state["verified"] is False
    assert llm.agents() == ["planner", "planner"]
    assert llm.calls[1][3][0] == ("assistant", "not json")           # the retry shows the bad reply
    assert "cannot be used" in llm.calls[1][3][1][1]
    assert routes(events)[-1] == ("planner", "finalize")


def test_a_planner_retry_that_works_goes_on_to_the_author(cfg, flaf):
    llm = FakeLlm(planner=["{}", c_spec()], sql_author=[GOOD], verifier=[PASS])
    state = run_graph(deps(cfg, flaf, llm, c_db()), REQUEST)
    assert state["verified"] is True and llm.agents() == ["planner", "planner", "sql_author", "verifier"]


def test_a_model_error_stops_the_run(cfg, flaf):
    llm = FakeLlm(planner=[LlmError("The model call failed (planner): timeout")])
    state = run_graph(deps(cfg, flaf, llm, FakeDb()), REQUEST)
    assert state["stop_reason"] == "llm_error" and "timeout" in state["error"] and state["verified"] is False


# ── the loop back to the author ──────────────────────────────────────────────────────────────────────────────────

def test_a_validator_fail_goes_back_without_touching_the_database(cfg, flaf, events):
    llm = FakeLlm(planner=[c_spec()], sql_author=[unsafe(), GOOD], verifier=[PASS])
    db = c_db()
    state = run_graph(deps(cfg, flaf, llm, db), REQUEST)
    assert ("validator", "sql_author") in routes(events)
    assert state["verified"] is True and state["author_calls"] == 2 and len(state["attempts"]) == 2
    assert not any("secret_1" in sql for sql in db.sent)
    retry = llm.calls[2][2]                                           # the second author call
    assert "ATTEMPT 2 OF 4" in retry and "secret_1" in retry and "[V02] chart" in retry
    assert state["best"] == 1


def test_a_static_fail_goes_back(cfg, flaf, events):
    fixed = reply(C_CHART.replace("DATEFROMPARTS(YEAR(GETDATE()), 1, 1)", "'2026-01-01'", 1), C_DRILL)
    llm = FakeLlm(planner=[c_spec()], sql_author=[fixed, GOOD], verifier=[PASS])
    state = run_graph(deps(cfg, flaf, llm, c_db()), REQUEST)
    assert ("sqlcheck", "sql_author") in routes(events)
    assert "[S02] chart" in llm.calls[2][2] and state["verified"] is True


def test_a_row_check_fail_goes_back(cfg, flaf, events):
    v1 = reply(C_CHART + "\n-- v1", C_DRILL)
    wrong_order = [[c, 0] for c in reversed(STATUS_C)]
    db = c_db()
    db.rules.insert(1, ("-- v1", c_db(wrong_order).rules[1][1]))      # the first chart answers out of order
    llm = FakeLlm(planner=[c_spec()], sql_author=[v1, GOOD], verifier=[PASS])
    state = run_graph(deps(cfg, flaf, llm, db), REQUEST)
    assert ("rowcheck", "sql_author") in routes(events)
    assert "[R04] chart" in llm.calls[2][2] and state["verified"] is True


def test_a_chart_error_under_the_default_set_goes_back_and_nothing_else_runs(cfg, flaf, events):
    v1 = reply(C_CHART + "\n-- v1", C_DRILL)
    db = c_db()
    db.rules.insert(0, ("-- v1", QueryResult(error="Invalid column name 'x'.")))
    llm = FakeLlm(planner=[c_spec()], sql_author=[v1, GOOD], verifier=[PASS])
    state = run_graph(deps(cfg, flaf, llm, db), REQUEST)
    assert ("executor", "sql_author") in routes(events)
    assert "-- v1" in db.sent[0] and "-- v1" not in db.sent[1] and "[FLAF Status]" not in db.sent[1]
    assert "Invalid column name" in llm.calls[2][2] and state["verified"] is True


def test_the_drilldown_runs_only_under_the_sets_where_the_chart_ran(cfg, flaf):
    inner = c_db()

    def db(sql, max_rows=100000):                                     # the first chart fails under last_year
        if "-- v1" in sql and "DATEFROMPARTS(YEAR(GETDATE()) - 1, 1, 1);" in sql:
            inner.sent.append(sql)
            return QueryResult(error="Arithmetic overflow.")
        return inner(sql, max_rows)

    llm = FakeLlm(planner=[c_spec()], sql_author=[reply(C_CHART + "\n-- v1", C_DRILL), GOOD], verifier=[PASS])
    state = run_graph(deps(cfg, flaf, llm, db), REQUEST)
    first = state["attempts"][0]
    assert first["runs"]["chart"]["last_year"]["error"]
    assert sorted(first["runs"]["drilldown"]) == ["default", "one_cluster"]
    assert any(c["id"] == "R01" and c["status"] == "FAIL" and c["run"] == "last_year" for c in first["row_checks"])
    assert state["verified"] is True


def test_the_verifier_fix_goes_back_with_its_issues(cfg, flaf, events):
    fix = json.dumps({"verdict": "fix", "issues": [{"severity": "high", "query": "chart", "rule": "7",
                                                    "text": "Overdue must use @as_of"}]})
    llm = FakeLlm(planner=[c_spec()], sql_author=[GOOD, reply(C_CHART + "\n-- v2", C_DRILL)],
                  verifier=[fix, PASS])
    state = run_graph(deps(cfg, flaf, llm, c_db()), REQUEST)
    assert ("verifier", "sql_author") in routes(events)
    assert "Overdue must use @as_of" in llm.calls[3][2] and state["verified"] is True


def test_a_pass_with_a_medium_issue_is_a_fix(cfg, flaf):
    medium = json.dumps({"verdict": "pass", "issues": [{"severity": "medium", "query": "chart", "rule": "7",
                                                        "text": "plant filter missing in one CTE"}]})
    llm = FakeLlm(planner=[c_spec()], sql_author=[GOOD, reply(C_CHART + "\n-- v2", C_DRILL)],
                  verifier=[medium, PASS])
    state = run_graph(deps(cfg, flaf, llm, c_db()), REQUEST)
    assert state["author_calls"] == 2 and state["verified"] is True


def test_an_unreadable_verifier_gets_one_reformat_then_counts_as_fix(cfg, flaf):
    llm = FakeLlm(planner=[c_spec()], sql_author=[GOOD, reply(C_CHART + "\n-- v2", C_DRILL)],
                  verifier=["hmm", "still not json", PASS])
    state = run_graph(deps(cfg, flaf, llm, c_db()), REQUEST)
    assert llm.calls[3][3][0] == ("assistant", "hmm")
    first = state["attempts"][0]["review"]
    assert first["verdict"] == "fix" and first["issues"][0]["severity"] == "high"
    assert state["verified"] is True and state["best"] == 1


def test_a_reply_that_cannot_be_parsed_is_an_attempt_and_gets_a_reformat(cfg, flaf):
    llm = FakeLlm(planner=[c_spec()], sql_author=["Sure! Here is the SQL you asked for.", GOOD], verifier=[PASS])
    state = run_graph(deps(cfg, flaf, llm, c_db()), REQUEST)
    history = llm.calls[2][3]
    assert history[0] == ("assistant", "Sure! Here is the SQL you asked for.")
    assert "could not be read" in history[1][1]
    assert state["author_calls"] == 2 and state["verified"] is True and state["best"] == 1


def test_the_budget_ends_the_loop(cfg, flaf, events):
    llm = FakeLlm(planner=[c_spec()], sql_author=[unsafe(n) for n in range(1, 6)])
    state = run_graph(deps(cfg, flaf, llm, c_db()), REQUEST)
    assert state["stop_reason"] == "budget" and state["verified"] is False
    assert state["author_calls"] == cfg.settings.budget.max_author_calls == len(state["attempts"])
    assert routes(events)[-1] == ("validator", "finalize")


def test_repeated_sql_ends_the_loop(cfg, flaf, events):
    same = unsafe(1)
    llm = FakeLlm(planner=[c_spec()], sql_author=[same, same.replace("SELECT", "select")])
    state = run_graph(deps(cfg, flaf, llm, c_db()), REQUEST)
    assert state["stop_reason"] == "repeated" and state["author_calls"] == 2 and len(state["attempts"]) == 1
    assert routes(events)[-1] == ("sql_author", "finalize")


def test_no_run_stops_after_the_static_checks(cfg, flaf, events):
    llm = FakeLlm(planner=[c_spec()], sql_author=[GOOD])
    db = FakeDb()
    state = run_graph(deps(cfg, flaf, llm, db), REQUEST, no_run=True)
    assert state["stop_reason"] == "no_run" and state["verified"] is False
    assert db.sent == [] and routes(events)[-1] == ("sqlcheck", "finalize")


# ── the executor ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_one_cluster_set_takes_the_first_cached_cluster_quoted_safely(cfg, flaf):
    llm = FakeLlm(planner=[c_spec()], sql_author=[GOOD], verifier=[PASS])
    db = c_db()
    d = deps(cfg, flaf, llm, db, load_cache=lambda area: flaf_cache(flaf, [("Nimr's", 3), ("South", 2)]))
    run_graph(d, REQUEST)
    assert any("DECLARE @cluster    NVARCHAR(500) = N'Nimr''s';" in s for s in db.sent)


def test_the_exact_text_sent_is_validated_again(cfg, flaf):
    bad = cfg.model_copy(deep=True)
    bad.settings.test_runs = [FilterSet.model_validate({"name": "default", "for": ["status"], "set": {}}),
                              FilterSet.model_validate({"name": "evil", "for": ["status"],
                                                      "set": {"start_date": "GETDATE(); DROP TABLE x"}})]
    llm = FakeLlm(planner=[c_spec()], sql_author=[GOOD])
    db = c_db()
    state = run_graph(deps(bad, flaf, llm, db), REQUEST)
    assert state["stop_reason"] == "unsafe" and state["verified"] is False
    assert not any("DROP TABLE" in s for s in db.sent)


def test_a_trend_reads_its_period_labels_from_the_periods_function(cfg, flaf):
    a_chart, a_drill = good_sql("A-chart.sql"), good_sql("A-drill.sql")
    months = [["Jan 2026"], ["Feb 2026"]]
    db = (FakeDb().add("SELECT [period_label] FROM", ["period_label"], months)
          .add("[Period]", A_DRILL_COLS, [])
          .add("= 'total';", ["Parameter", *A], [["Total", 0, 0]])
          .add("AS [Parameter]", ["Parameter", *A], [[m[0], 0, 0] for m in months]))
    llm = FakeLlm(planner=[a_spec()], sql_author=[reply(a_chart, a_drill)], verifier=[PASS])
    state = run_graph(deps(cfg, flaf, llm, db), "FLAF issued less than 90 days before rig on, by month")
    periods_sql = [s for s in db.sent if "SELECT [period_label] FROM" in s]
    assert len(periods_sql) == 3                                      # default, last_year, one_cluster; not total
    assert all("DECLARE @mode       VARCHAR(10)   = 'monthly';" in s for s in periods_sql)
    assert "OPTION (MAXRECURSION 0)" in periods_sql[0]
    r05 = [c for c in state["row_checks"] if c["id"] == "R05"]
    assert len(r05) == 4 and all(c["status"] == "PASS" for c in r05)
    assert state["verified"] is True


# ── the best attempt ─────────────────────────────────────────────────────────────────────────────────────────────

def _attempt(fails=0, verdict="", high=0, refused=False, queries=True):
    checks = [{"id": "X", "status": "FAIL"}] * fails
    return {"queries": {"chart": "SELECT 1"} if queries else {},
            "validation": [{"id": "V01", "status": "FAIL" if refused else "PASS"}],
            "static_checks": [], "row_checks": checks,
            "review": {"verdict": verdict, "issues": [{"severity": "high"}] * high} if verdict else {}}


def test_the_best_attempt_has_the_fewest_fails_then_a_pass_then_fewest_issues_then_is_latest():
    assert pick_best([_attempt(fails=2), _attempt(fails=1), _attempt(fails=3)]) == 1
    assert pick_best([_attempt(verdict="pass"), _attempt(verdict="fix", high=1)]) == 0
    assert pick_best([_attempt(verdict="fix", high=1), _attempt(verdict="fix", high=2)]) == 0
    assert pick_best([_attempt(), _attempt()]) == 1


def test_sql_the_validator_refused_is_never_preferred_to_sql_it_accepted():
    assert pick_best([_attempt(fails=3), _attempt(refused=True)]) == 0


def test_an_attempt_without_queries_is_never_the_best():
    assert pick_best([_attempt(fails=5), _attempt(queries=False)]) == 0
    assert pick_best([]) == -1
