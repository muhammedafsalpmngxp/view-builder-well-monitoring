"""build() end to end on the fakes: the files of out/<run-id>/ (design 6)."""
from __future__ import annotations

import json

from app.runner import build

from test_graph_routing import GOOD, PASS, REQUEST, FakeLlm, c_db, c_spec, flaf_cache, unsafe


def _build(cfg, flaf, tmp_path, llm, db, **kw):
    cfg = cfg.model_copy(deep=True)
    cfg.settings.output = {"dir": str(tmp_path / "out")}
    return build(REQUEST, cfg=cfg, llm=llm, run_sql=db, load_cache=lambda a: flaf_cache(flaf), **kw)


def test_a_verified_run_writes_the_sql_meta_report_and_trace(cfg, flaf, tmp_path):
    res = _build(cfg, flaf, tmp_path, FakeLlm(planner=[c_spec()], sql_author=[GOOD], verifier=[PASS]), c_db())
    assert res.verified and res.stop_reason == "verified" and "-flaf-" in res.run_id
    folder = tmp_path / "out" / res.run_id
    names = sorted(p.name for p in folder.iterdir())
    assert names == ["chart.sql", "drilldown.sql", "meta.json", "report.md", "trace.jsonl"]
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    assert meta["verified"] is True and meta["best_attempt"] == 1 and meta["files"] == ["chart.sql", "drilldown.sql"]
    assert (folder / "report.md").read_text(encoding="utf-8").startswith("# VERIFIED")
    trace = [json.loads(x) for x in (folder / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [t["node"] for t in trace if "node" in t][-1] == "finalize"
    assert "SELECT" in res.queries["chart"]


def test_a_run_that_spends_its_budget_still_writes_the_best_attempt(cfg, flaf, tmp_path):
    llm = FakeLlm(planner=[c_spec()], sql_author=[unsafe(n) for n in range(1, 5)])
    res = _build(cfg, flaf, tmp_path, llm, c_db())
    assert not res.verified and res.stop_reason == "budget"
    report = (tmp_path / "out" / res.run_id / "report.md").read_text(encoding="utf-8")
    assert report.startswith("# NOT VERIFIED") and "## Attempt 4" in report


def test_sql_the_validator_refused_is_never_written_or_returned_as_the_answer(cfg, flaf, tmp_path):
    llm = FakeLlm(planner=[c_spec()], sql_author=[unsafe(n) for n in range(1, 5)])
    res = _build(cfg, flaf, tmp_path, llm, c_db())
    folder = tmp_path / "out" / res.run_id
    assert not (folder / "chart.sql").exists() and not (folder / "drilldown.sql").exists()
    assert res.queries == {}
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    assert meta["files"] == []
    assert "refused" in (folder / "report.md").read_text(encoding="utf-8").lower()
