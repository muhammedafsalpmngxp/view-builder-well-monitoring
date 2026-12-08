"""The cache (design 11): folder key, atomic files, the builder (on a scripted fake database), loading, freshness and
the prompt slice."""
from __future__ import annotations

import json
import time

import pytest

from app.cache import context, store
from app.cache.builder import Builder
from app.config import get_config
from app.rules import Area
from app.safety.gate import gate_problems

from conftest import FakeDb

TABLES = ["well.well_master", "ref.cluster"]
AREA = Area(name="t", tables=TABLES, table_functions=["dbo.fn_GetPeriods"],
            date_columns=["ex_rig_on_date", "flaf_issue_date"])


def fake_catalog(extra_column: bool = False) -> FakeDb:
    cols = [["well", "well_master", "well_id", "nvarchar", 50, None, None, "NO", 1],
            ["well", "well_master", "cluster_code", "nvarchar", 20, None, None, "YES", 2],
            ["well", "well_master", "ex_rig_on_date", "nvarchar", 30, None, None, "YES", 3],
            ["well", "well_master", "flaf_issue_date", "nvarchar", 30, None, None, "YES", 4],
            ["well", "well_master", "password_hash", "nvarchar", 100, None, None, "YES", 5],
            ["ref", "cluster", "cluster_code", "nvarchar", 20, None, None, "NO", 1],
            ["ref", "cluster", "cluster_name", "nvarchar", 100, None, None, "YES", 2]]
    if extra_column:
        cols.append(["ref", "cluster", "region", "nvarchar", 20, None, None, "YES", 3])
    db = FakeDb()
    db.add("INFORMATION_SCHEMA.COLUMNS", ["s", "t", "c", "type", "len", "p", "sc", "null", "pos"], cols)
    db.add("is_primary_key", ["s", "t", "c"], [["well", "well_master", "well_id"], ["ref", "cluster", "cluster_code"]])
    db.add("sys.foreign_key_columns", ["fs", "ft", "fc", "ts", "tt", "tc"],
           [["well", "well_master", "cluster_code", "ref", "cluster", "cluster_code"]])
    db.add("o.type IN ('U', 'V')", ["s", "t", "type", "rows"],
           [["well", "well_master", "USER_TABLE", 10], ["ref", "cluster", "USER_TABLE", 3]])
    db.add("sys.parameters", ["part", "name", "type", "len", "id"],
           [["p", "@start_date", "date", 3, 1], ["p", "@end_date", "date", 3, 2], ["p", "@mode", "varchar", 10, 3],
            ["c", "seq", "int", 4, 1], ["c", "period_label", "nvarchar", 200, 2]])
    # profiles: total, then (non-null, distinct, min, max) per column, in column order
    db.add("FROM [AlTasnimBI].[well].[well_master]) AS p;", ["x"] * 17,
           [[10, 10, 10, None, None, 8, 2, None, None, 9, 9, "2026-01-01", "2026-12-01", 5, 5, "2026-01-05",
             "2026-06-01"]])
    db.add("FROM [AlTasnimBI].[ref].[cluster]) AS p;", ["x"] * (9 + 4 * extra_column),
           [[3, 3, 3, None, None, 3, 3, None, None] + ([3, 1, None, None] if extra_column else [])])
    for col, vals in {"well_id": [["W1", 1], ["W2", 1]], "cluster_code": [["C1", 6], ["C2", 2]],
                      "ex_rig_on_date": [["2026-01-01", 1]], "flaf_issue_date": [["2026-01-05", 1]],
                      "cluster_name": [["North", 1], ["East", 1], ["South", 1]], "region": [["R", 3]]}.items():
        db.add(f"p.[{col}], COUNT_BIG(1)", ["v", "n"], vals)
    db.add("SELECT DISTINCT TOP", ["cluster_code", "cluster_name"], [["C1", "North"], ["C2", "East"], ["C3", "South"]])
    return db


@pytest.fixture
def built(tmp_home):
    cfg = get_config()
    db = fake_catalog()
    folder = store.cache_dir(cfg, TABLES)
    Builder(cfg, db).build(TABLES, ["dbo.fn_GetPeriods"], AREA.date_columns, folder)
    return cfg, db, folder


# ── store ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_cache_key_ignores_table_order_and_changes_with_hidden_columns(cfg):
    key = store.cache_key(cfg, ["b.t", "a.t"])
    assert key == store.cache_key(cfg, ["a.t", "b.t"])
    assert key.startswith("AlTasnimBI-") and len(key) == len("AlTasnimBI-") + 16
    hidden = cfg.model_copy(update={"allowlist": cfg.allowlist.model_copy(update={"hidden_columns": ["x.y.z"]})})
    assert store.cache_key(hidden, ["a.t", "b.t"]) != key


def test_atomic_write_leaves_no_temp_file(tmp_path):
    store.write_json(tmp_path / "a" / "b.json", {"x": 1})
    assert json.loads((tmp_path / "a" / "b.json").read_text(encoding="utf-8")) == {"x": 1}
    assert [p.name for p in (tmp_path / "a").iterdir()] == ["b.json"]


def test_fingerprint_ignores_key_order():
    assert store.fingerprint({"a": 1, "b": [1, 2]}) == store.fingerprint({"b": [1, 2], "a": 1})


# ── builder ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_every_sql_the_builder_sends_passes_the_read_only_gate(built):
    cfg, db, _folder = built
    assert db.sent
    for sql in db.sent:
        assert gate_problems(sql, cfg.allowlist, cfg.settings.limits) == [], sql


def test_secret_columns_never_reach_the_cache_files(built):
    _cfg, db, folder = built
    for f in folder.iterdir():
        assert "password_hash" not in f.read_text(encoding="utf-8"), f.name
    assert not any("password_hash" in sql for sql in db.sent)


def test_schema_and_functions_files(built):
    _cfg, _db, folder = built
    assert (folder / store.SCHEMA).read_text(encoding="utf-8") == (
        "TABLE well.well_master\n"
        "  - well_id nvarchar(50) NOT NULL PK\n"
        "  - cluster_code nvarchar(20)\n"
        "  - ex_rig_on_date nvarchar(30)\n"
        "  - flaf_issue_date nvarchar(30)\n"
        "  FK: cluster_code -> ref.cluster.cluster_code\n\n"
        "TABLE ref.cluster\n"
        "  - cluster_code nvarchar(20) NOT NULL PK\n"
        "  - cluster_name nvarchar(100)\n")
    assert (folder / store.FUNCTIONS).read_text(encoding="utf-8") == (
        "dbo.fn_GetPeriods(@start_date date, @end_date date, @mode varchar(10)) -> seq int, period_label nvarchar(100)\n")


def test_profiles_hold_counts_ranges_and_values(built):
    _cfg, _db, folder = built
    prof = json.loads((folder / store.PROFILES).read_text(encoding="utf-8"))["tables"]
    rig = prof["well.well_master"]["ex_rig_on_date"]
    assert (rig["rows"], rig["empty"], rig["distinct"], rig["min"], rig["max"], rig["as_date"]) == (
        10, 1, 9, "2026-01-01", "2026-12-01", True)
    assert prof["well.well_master"]["cluster_code"]["values"] == [["C1", 6], ["C2", 2]]
    assert prof["well.well_master"]["cluster_code"]["empty"] == 2
    assert "North|" not in (folder / store.HINTS).read_text(encoding="utf-8")
    assert "- ref.cluster (cluster_code, cluster_name): C1|North; C2|East; C3|South" in (
        folder / store.HINTS).read_text(encoding="utf-8")


# ── loading, freshness, rebuilds ─────────────────────────────────────────────────────────────────────────────────

def test_no_database_settings_and_no_cache_gives_an_empty_cache(tmp_home):
    data = context.ensure(get_config(), AREA)
    assert data.empty


def test_ensure_builds_once_then_reuses_and_rebuilds_when_the_structure_changes(tmp_home):
    cfg = get_config()
    first = fake_catalog()
    data = context.ensure(cfg, AREA, run=first)
    assert data.tables == {"well.well_master", "ref.cluster"}
    assert any("COUNT_BIG(1)" in s for s in first.sent)

    same = fake_catalog()
    context.ensure(cfg, AREA, run=same)
    assert not any("COUNT_BIG(1)" in s for s in same.sent), "a current cache must not be profiled again"

    changed = fake_catalog(extra_column=True)
    data = context.ensure(cfg, AREA, run=changed)
    assert any("COUNT_BIG(1)" in s for s in changed.sent)
    assert [c["name"] for c in data.structure["tables"]["ref.cluster"]["columns"]] == [
        "cluster_code", "cluster_name", "region"]


def test_an_old_cache_is_rebuilt(tmp_home):
    cfg = get_config()
    context.ensure(cfg, AREA, run=fake_catalog())
    folder = store.cache_dir(cfg, AREA.tables)
    meta = store.read_json(folder / store.META)
    meta["built_at"] = time.time() - (cfg.settings.cache.max_age_hours + 1) * 3600
    store.write_json(folder / store.META, meta)
    again = fake_catalog()
    context.ensure(cfg, AREA, run=again)
    assert any("COUNT_BIG(1)" in s for s in again.sent)


# ── the prompt slice ─────────────────────────────────────────────────────────────────────────────────────────────

def test_schema_block_shows_columns_values_and_ranges(built):
    cfg, _db, folder = built
    block = context.schema_block(context.load(folder), AREA, cfg)
    assert "TABLE well.well_master  -> [AlTasnimBI].[well].[well_master]  (10 rows)" in block
    assert "  - ex_rig_on_date nvarchar(30) | 9 values, most common: 2026-01-01 | 2026-01-01 … 2026-12-01 (as dates)" in block
    assert "  - cluster_name nvarchar(100) | 3 values: North, East, South" in block
    assert "dbo.fn_GetPeriods(@start_date date" in block


def test_schema_block_without_values_has_names_and_types_only(built):
    cfg, _db, folder = built
    block = context.schema_block(context.load(folder), AREA, cfg, with_values=False)
    assert "  - cluster_name nvarchar(100)\n" in block and "North" not in block and "rows)" not in block


def _with_budget(cfg, chars):
    return cfg.model_copy(update={"settings": cfg.settings.model_copy(update={
        "cache": cfg.settings.cache.model_copy(update={"prompt_budget_chars": chars})})})


@pytest.mark.parametrize("budget", [900, 700])
def test_schema_block_trims_values_not_columns_to_fit_the_budget(built, budget):
    # columns alone need about 615 characters here; with every value about 1,070; the value hints add about 270
    cfg, _db, folder = built
    block = context.schema_block(context.load(folder), AREA, _with_budget(cfg, budget))
    assert len(block) <= budget
    for col in ("well_id", "cluster_code", "ex_rig_on_date", "flaf_issue_date", "cluster_name"):
        assert f"  - {col} " in block
    assert "3 values: North" not in block


def test_corpus_first_value_and_distinct_count(built):
    _cfg, _db, folder = built
    data = context.load(folder)
    corpus = context.corpus(data, AREA, "RULES Text", "Request Words")
    assert "rules text" in corpus and "request words" in corpus and "north" in corpus and "c1" in corpus
    assert context.first_value(data, "ref.cluster.cluster_name") == "East"
    assert context.distinct_count(data, "ref.cluster.cluster_name") == 3
    assert context.first_value(data, "bad") == ""
# ── the one-cluster test run (bug fix 2026-12-08: it took the alphabetically first cluster, which had no records) ──

CLUSTER_AREA = Area(name="t", tables=TABLES, cluster_names="ref.cluster.cluster_name", cluster_key="cluster_code",
                    cluster_used_in="well.well_master.cluster_code")


def test_the_cache_ranks_clusters_by_the_records_that_use_them_and_the_test_run_takes_the_first(tmp_home):
    cfg = get_config()
    db = fake_catalog().add("AS records", ["name", "records"], [["South", 7], ["North", 2]])
    folder = store.cache_dir(cfg, TABLES)
    Builder(cfg, db).build(TABLES, [], AREA.date_columns, folder, cluster=CLUSTER_AREA)
    sql = next(s for s in db.sent if "AS records" in s)
    assert gate_problems(sql, cfg.allowlist, cfg.settings.limits) == []
    assert "JOIN [AlTasnimBI].[well].[well_master] AS u ON u.[cluster_code] = c.[cluster_code]" in sql
    data = context.load(folder)
    assert data.meta["cluster_ranked"] == [["South", 7], ["North", 2]]
    assert context.test_cluster(data, CLUSTER_AREA) == "South"


def test_without_a_ranking_the_test_run_takes_the_most_frequent_cached_name_then_the_first_by_name(built):
    _cfg, _db, folder = built
    data = context.load(folder)
    assert context.test_cluster(data, CLUSTER_AREA) == "East"            # the cache was built without the link
    data.profiles["ref.cluster"]["cluster_name"]["values"] = [["aml", 1], ["Bravo", 4], ["Ab", 4]]
    assert context.test_cluster(data, CLUSTER_AREA) == "Ab"


def test_a_cluster_link_outside_the_area_tables_is_not_queried(tmp_home):
    cfg = get_config()
    db = fake_catalog()
    bad = CLUSTER_AREA.model_copy(update={"cluster_used_in": "dbo.secret.cluster_code"})
    Builder(cfg, db).build(TABLES, [], AREA.date_columns, store.cache_dir(cfg, TABLES), cluster=bad)
    assert not any("AS records" in s for s in db.sent)
