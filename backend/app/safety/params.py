"""Dashboard parameters: the rule the dashboards use to put a filter value into a query (ported from TWise
viewbuild's sqlscript.py), and the chart kind a query reads as."""
from __future__ import annotations

import re


def override(sql: str, name: str, value: str) -> str:
    """Replaces the default of ``DECLARE @name TYPE = default;`` (on one line) with ``value``. Unchanged when the
    parameter is not declared that way."""
    clean = re.escape(name.lstrip("@"))
    return re.sub(rf"(DECLARE\s+@{clean}\b[^=;\r\n]*=\s*)([^;\r\n]+)(;?)",
                  lambda m: m.group(1) + value + m.group(3), sql, count=1, flags=re.I)


def can_bind(sql: str, name: str) -> bool:
    """A dashboard can set the parameter: ``DECLARE @name TYPE = default;`` on one line."""
    return override(sql, name, "@pCheck") != sql


def default_of(sql: str, name: str) -> str | None:
    m = re.search(rf"DECLARE\s+@{re.escape(name.lstrip('@'))}\b[^=;\r\n]*=\s*([^;\r\n]+)", sql, re.I)
    return m.group(1).strip() if m else None


def declared_type(sql: str, name: str) -> str | None:
    """The declared type, upper case and without spaces: 'NVARCHAR(500)'."""
    m = re.search(rf"DECLARE\s+@{re.escape(name.lstrip('@'))}\b\s+(?:AS\s+)?([A-Za-z]+\s*(?:\([^)]*\))?)", sql, re.I)
    return re.sub(r"\s+", "", m.group(1)).upper() if m else None


def declare_count(sql: str, name: str) -> int:
    return len(re.findall(rf"DECLARE\s+@{re.escape(name.lstrip('@'))}\b", sql, re.I))


def is_fixed_date(value: str | None) -> bool:
    """A default that is a fixed date ('2026-01-01') instead of one worked out from today."""
    return value is not None and re.fullmatch(r"N?'\d{4}-?\d{2}-?\d{2}'", value.strip()) is not None


def kind_of(sql: str, periods_function: str = "fn_GetPeriods", mode_parameter: str = "mode") -> str:
    """trend when the query reads the periods function or declares the period parameter, else status."""
    fn = periods_function.split(".")[-1]
    pattern = re.escape(fn) + r"|DECLARE\s+@" + re.escape(mode_parameter) + r"\b"
    return "trend" if re.search(pattern, sql or "", re.I) else "status"


def sql_text(value: str) -> str:
    """A text value as an N'...' literal."""
    return "N'" + value.replace("'", "''") + "'"
