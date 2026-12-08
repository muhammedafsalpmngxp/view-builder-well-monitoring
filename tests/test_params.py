"""Dashboard parameters: how a dashboard replaces a default, and the chart kind a query reads as."""
from __future__ import annotations

import pytest

from sqlviewbuilder.safety import params

SQL = ("DECLARE @start_date DATE          = DATEFROMPARTS(YEAR(GETDATE()), 1, 1);\n"
       "DECLARE @mode       VARCHAR(10)   = 'monthly';\n"
       "DECLARE @cluster    NVARCHAR(500) = NULL;\n"
       "SELECT 1 AS [a];")


def test_override_replaces_only_the_default_of_that_parameter():
    out = params.override(SQL, "cluster", "N'North'")
    assert "DECLARE @cluster    NVARCHAR(500) = N'North';" in out
    assert "DECLARE @mode       VARCHAR(10)   = 'monthly';" in out


def test_override_leaves_a_prefix_named_parameter_alone():
    sql = "DECLARE @mode_x VARCHAR(10) = 'a';\nDECLARE @mode VARCHAR(10) = 'b';"
    assert params.override(sql, "mode", "'total'") == "DECLARE @mode_x VARCHAR(10) = 'a';\nDECLARE @mode VARCHAR(10) = 'total';"


def test_a_parameter_split_over_two_lines_cannot_be_bound():
    assert params.can_bind(SQL, "start_date")
    assert not params.can_bind("DECLARE @x DATE\n = NULL;", "x")
    assert not params.can_bind(SQL, "plant")


def test_default_type_and_count():
    assert params.default_of(SQL, "mode") == "'monthly'"
    assert params.declared_type(SQL, "cluster") == "NVARCHAR(500)"
    assert params.declare_count(SQL + "\nDECLARE @mode VARCHAR(10) = 'x';", "mode") == 2


@pytest.mark.parametrize("value, fixed", [("'2026-01-01'", True), ("N'20260101'", True), ("NULL", False),
                                          ("DATEFROMPARTS(YEAR(GETDATE()), 1, 1)", False), (None, False)])
def test_is_fixed_date(value, fixed):
    assert params.is_fixed_date(value) is fixed


def test_kind_of_reads_trend_from_the_periods_function_or_mode():
    assert params.kind_of("SELECT p.x FROM [AlTasnimBI].[dbo].[fn_GetPeriods](@s, @e, @m) p") == "trend"
    assert params.kind_of(SQL) == "trend"
    assert params.kind_of("DECLARE @start_date DATE = NULL; SELECT 1 AS [Category], 2 AS [Value]") == "status"


def test_sql_text_escapes_quotes():
    assert params.sql_text("O'Neil") == "N'O''Neil'"
