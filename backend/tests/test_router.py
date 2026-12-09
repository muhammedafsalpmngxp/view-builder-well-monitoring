"""The router node (option C, 2026-12-08): the subject comes from the caller's choice, else the request's keywords,
else one small LLM call that may only pick a subject of domain/index.yaml (or none). Code checks the answer."""
from __future__ import annotations

import json

from app import rules
from app.graph.build import run_graph

from test_graph_routing import GOOD, PASS, REQUEST, FakeLlm, c_db, c_spec, deps, events, nodes_run, routes  # noqa: F401 (events is a fixture)

NO_KEYWORD = "flowline documents status of the wells"


def pick(area: str, why: str = "") -> str:
    return json.dumps({"area": area, "why": why})


def test_a_keyword_picks_the_subject_without_any_model_call(cfg, flaf, events):
    llm = FakeLlm(planner=[c_spec()], sql_author=[GOOD], verifier=[PASS])
    state = run_graph(deps(cfg, flaf, llm, c_db()), REQUEST)
    assert state["area"] == "flaf" and state["area_source"] == "keywords" and state["verified"] is True
    assert llm.agents() == ["planner", "sql_author", "verifier"]
    assert nodes_run(events)[:2] == ["router", "load_context"]


def test_the_callers_choice_is_used_as_it_is(cfg, flaf):
    llm = FakeLlm(planner=[c_spec()], sql_author=[GOOD], verifier=[PASS])
    state = run_graph(deps(cfg, flaf, llm, c_db()), NO_KEYWORD, area_hint="FLAF")
    assert state["area"] == "flaf" and state["area_source"] == "chosen" and "router" not in llm.agents()


def test_an_unknown_choice_stops_before_any_model_call(cfg, flaf, events):
    llm = FakeLlm()
    state = run_graph(deps(cfg, flaf, llm, c_db()), REQUEST, area_hint="crew")
    assert state["stop_reason"] == "no_rules" and llm.calls == []
    assert routes(events) == [("router", "finalize")]


def test_without_a_keyword_the_model_picks_from_the_subjects_and_the_run_goes_on(cfg, flaf):
    llm = FakeLlm(router=[pick("flaf", "flowline documents")], planner=[c_spec()], sql_author=[GOOD],
                  verifier=[PASS])
    state = run_graph(deps(cfg, flaf, llm, c_db()), NO_KEYWORD)
    assert state["area"] == "flaf" and state["area_source"] == "llm" and state["verified"] is True
    assert llm.agents() == ["router", "planner", "sql_author", "verifier"]
    _agent, system, user, _history = llm.calls[0]
    assert "BUSINESS RULES" not in system                                # no rules file is sent to the router
    assert NO_KEYWORD in user and "flaf" in user and flaf.title in user and flaf.description in user


def test_the_model_saying_none_stops_the_run_with_its_reason(cfg, flaf, events):
    llm = FakeLlm(router=[pick("none", "the request is about crew revenue")])
    state = run_graph(deps(cfg, flaf, llm, c_db()), "crew revenue by month")
    assert state["stop_reason"] == "no_rules" and state["verified"] is False
    assert "crew revenue" in state["error"] and "flaf" in state["error"]
    assert routes(events) == [("router", "finalize")] and llm.agents() == ["router"]


def test_a_subject_the_model_invents_is_refused_once_then_the_run_stops(cfg, flaf):
    llm = FakeLlm(router=[pick("crew"), pick("../../secrets")])
    state = run_graph(deps(cfg, flaf, llm, c_db()), NO_KEYWORD)
    assert state["stop_reason"] == "no_rules" and llm.agents() == ["router", "router"]
    assert "flaf" in llm.calls[1][3][-1][1]                              # the retry names the allowed subjects


def test_an_unreadable_reply_gets_one_reformat(cfg, flaf):
    llm = FakeLlm(router=["it is FLAF I think", pick("flaf")], planner=[c_spec()], sql_author=[GOOD],
                  verifier=[PASS])
    state = run_graph(deps(cfg, flaf, llm, c_db()), NO_KEYWORD)
    assert state["area"] == "flaf" and state["verified"] is True
    assert llm.calls[1][3][0] == ("assistant", "it is FLAF I think")


def test_with_the_model_turned_off_a_request_without_a_keyword_stops(cfg, flaf):
    off = cfg.model_copy(deep=True)
    off.settings.router.use_llm = False
    llm = FakeLlm()
    state = run_graph(deps(off, flaf, llm, c_db()), NO_KEYWORD)
    assert state["stop_reason"] == "no_rules" and llm.calls == [] and "names no subject" in state["error"]


def test_keyword_winners_are_whole_words_and_ties_are_kept():
    assert rules.keyword_winners("Show FLAFs pending by month") == ["flaf"]
    assert rules.keyword_winners("flafing around") == []
    assert rules.keyword_winners("") == []
