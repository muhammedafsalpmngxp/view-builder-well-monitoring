"""The sqlglot side of the validator and the helpers the static checks use (design 8.4, check 2)."""
from __future__ import annotations

from app.safety import ast_check

from conftest import good_sql


def test_unparseable_sql_is_refused(cfg, flaf):
    problems = ast_check.ast_problems("SELECT FROM WHERE", cfg.allowlist, flaf.table_set)
    assert problems and "cannot parse" in problems[0]


def test_area_tables_and_the_periods_function_in_three_parts_pass(cfg, flaf):
    sql = ("DECLARE @s DATE = CAST(GETDATE() AS DATE);\n"
           "SELECT p.[period_label], w.[well_id]\n"
           "FROM [AlTasnimBI].[dbo].[fn_GetPeriods](@s, @s, 'monthly') p\n"
           "CROSS JOIN [AlTasnimBI].[well].[well_master] w\n"
           "WHERE w.[well_id] IN (SELECT value FROM STRING_SPLIT(N'a,b', N','));")
    assert ast_check.ast_problems(sql, cfg.allowlist, flaf.table_set) == []


def test_a_cte_is_read_by_its_bare_name(cfg, flaf):
    sql = "WITH Wells AS (SELECT w.[well_id] FROM [AlTasnimBI].[well].[well_master] w) SELECT x.[well_id] FROM Wells x;"
    assert ast_check.ast_problems(sql, cfg.allowlist, flaf.table_set) == []


def test_a_bare_name_that_is_not_a_cte_is_refused(cfg, flaf):
    sql = "WITH Wells AS (SELECT 1 AS [a]) SELECT x.[a] FROM Other x;"
    assert any("three parts" in p for p in ast_check.ast_problems(sql, cfg.allowlist, flaf.table_set))


def test_count_star_is_allowed(cfg, flaf):
    sql = "SELECT COUNT(*) AS [n] FROM [AlTasnimBI].[well].[well_master] w;"
    assert ast_check.ast_problems(sql, cfg.allowlist, flaf.table_set) == []


def test_a_hidden_column_from_the_allowlist_is_refused(cfg, flaf):
    allow = cfg.allowlist.model_copy(update={"hidden_columns": ["well.well_master.well_name"]})
    sql = "SELECT w.[well_name] FROM [AlTasnimBI].[well].[well_master] w;"
    assert any("hidden" in p for p in ast_check.ast_problems(sql, allow, flaf.table_set))


def test_final_aliases_of_a_trend_chart():
    assert ast_check.final_aliases(good_sql("Issued-chart.sql")) == ["Parameter", "Actual - Issued (Nos)"]


def test_final_aliases_of_a_union_use_the_first_select():
    assert ast_check.final_aliases("SELECT 1 AS [a], 2 AS [b] UNION ALL SELECT 3, 4") == ["a", "b"]


def test_ctes_are_named_in_lower_case_with_whitespace_collapsed():
    sql = "WITH Wells AS (SELECT   w.a\n FROM t w) SELECT a FROM Wells"
    assert ast_check.ctes(sql) == {"wells": "select w.a from t as w"}


def test_a_comment_after_the_last_statement_is_only_a_comment(cfg, flaf):
    tables = {t.lower() for t in flaf.tables}
    sql = good_sql("C-chart.sql") + "\n-- written by the author"
    assert ast_check.ast_problems(sql, cfg.allowlist, tables) == []
    assert ast_check.ast_problems(sql + "\nDROP TABLE x;", cfg.allowlist, tables) != []


def test_more_ordinary_built_ins_pass_for_charts_beyond_the_samples(cfg, flaf):
    """Bug fix 2026-12-08: the list came only from the 17 sample queries; other charts need a few more read-only
    built-ins (date parts, string lists, window values, the sign of a gap)."""
    from app.safety import validate
    sql = ("SET NOCOUNT ON;\n"
           "SELECT DATEPART(month, w.[ex_rig_on_date]) AS [m], STRING_AGG(w.[well_id], N', ') AS [ids],\n"
           "       CONCAT_WS(N' - ', w.[well_id], w.[cluster_code]) AS [label], SIGN(COUNT_BIG(1)) AS [s],\n"
           "       PATINDEX(N'%[0-9]%', w.[well_id]) AS [p], LTRIM(RTRIM(w.[well_id])) AS [t],\n"
           "       FIRST_VALUE(w.[well_id]) OVER (ORDER BY w.[well_id]) AS [f],\n"
           "       LAST_VALUE(w.[well_id]) OVER (ORDER BY w.[well_id]) AS [l], NTILE(4) OVER (ORDER BY w.[well_id]) AS [q]\n"
           "FROM [AlTasnimBI].[well].[well_master] w\n"
           "GROUP BY w.[ex_rig_on_date], w.[well_id], w.[cluster_code];")
    assert ast_check.ast_problems(sql, cfg.allowlist, flaf.table_set) == []
    assert validate(sql, cfg.allowlist, cfg.settings.limits, flaf.table_set)[0] == []
