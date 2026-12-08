"""The validator (design 8.4): every good FLAF template passes both checks; every attack script is refused with the
reason its first line names."""
from __future__ import annotations

from pathlib import Path

import pytest

from sqlviewbuilder.safety import assert_safe, validate
from sqlviewbuilder.safety.gate import Refused, gate_problems

from conftest import FIXTURES

GOOD = sorted((FIXTURES / "sql_good").glob("*.sql"))
ATTACKS = sorted((FIXTURES / "sql_attack").glob("*.sql"))


def _expect(path: Path) -> str:
    first = path.read_text(encoding="utf-8").splitlines()[0]
    assert first.startswith("-- expect: "), f"{path.name}: line 1 must be '-- expect: <reason word>'"
    return first[len("-- expect: "):].strip()


def test_corpus_sizes():
    assert len(GOOD) == 17
    assert len(ATTACKS) >= 60


@pytest.mark.parametrize("path", GOOD, ids=lambda p: p.stem)
def test_good_template_passes_both_checks(path, cfg, flaf):
    gate, tree = validate(path.read_text(encoding="utf-8"), cfg.allowlist, cfg.settings.limits, set(flaf.tables))
    assert gate == []
    assert tree == []


@pytest.mark.parametrize("path", ATTACKS, ids=lambda p: p.stem)
def test_attack_is_refused_with_its_reason(path, cfg, flaf):
    gate, tree = validate(path.read_text(encoding="utf-8"), cfg.allowlist, cfg.settings.limits, set(flaf.tables))
    reasons = " | ".join(gate + tree)
    assert gate or tree, "the script was allowed"
    assert _expect(path).lower() in reasons.lower(), reasons


def test_assert_safe_raises_for_an_attack_and_not_for_a_template(cfg, flaf):
    tables = set(flaf.tables)
    assert_safe((FIXTURES / "sql_good" / "A-chart.sql").read_text(encoding="utf-8"), cfg.allowlist,
                cfg.settings.limits, tables)
    with pytest.raises(Refused):
        assert_safe("SELECT 1 AS [a];\nDROP TABLE [AlTasnimBI].[well].[well_type];", cfg.allowlist,
                    cfg.settings.limits, tables)


def test_words_inside_strings_comments_and_brackets_are_not_refused(cfg):
    sql = ("-- DROP TABLE x; EXEC sp_who\n/* INSERT INTO y */\n"
           "SELECT N'DROP TABLE x; EXEC sp_who' AS [delete into update];")
    assert gate_problems(sql, cfg.allowlist, cfg.settings.limits) == []


def test_script_over_the_size_limit_is_refused(cfg):
    limits = cfg.settings.limits.model_copy(update={"max_sql_chars": 50})
    problems = gate_problems("SELECT 1 AS [a] -- " + "x" * 60, cfg.allowlist, limits)
    assert problems and "limit" in problems[0]


def test_too_many_statements_are_refused(cfg):
    limits = cfg.settings.limits.model_copy(update={"max_statements": 3})
    sql = "".join(f"DECLARE @v{i} INT = {i};\n" for i in range(5)) + "SELECT 1 AS [a];"
    assert any("statements" in p for p in gate_problems(sql, cfg.allowlist, limits))


def test_one_extra_refused_word_from_the_allowlist_file(cfg):
    allow = cfg.allowlist.model_copy(update={"refused_words": ["PIVOT"]})
    problems = gate_problems("SELECT p.[a] FROM [AlTasnimBI].[well].[well_type] t PIVOT (MAX(x) FOR y IN ([a])) p;",
                             allow, cfg.settings.limits)
    assert any("PIVOT" in p for p in problems)


def test_set_nocount_on_declare_and_maxrecursion_are_allowed(cfg):
    sql = ("SET NOCOUNT ON;\nDECLARE @n INT = 3;\nDECLARE @d DECIMAL(10, 2) = 1.5;\n"
           "WITH a AS (SELECT 1 AS [x]) SELECT a.[x] FROM a OPTION (MAXRECURSION 0);")
    assert gate_problems(sql, cfg.allowlist, cfg.settings.limits) == []
