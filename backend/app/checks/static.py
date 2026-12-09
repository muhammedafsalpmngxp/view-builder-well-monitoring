"""S01-S15: the business-shape checks a program can make before anything runs (design 8.5).

Each check is a small function (queries, ctx) -> list of check dicts. FAIL goes back to the author, WARN goes on to
the verifier.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

from sqlglot import exp

from app.checks.model import FAIL, PASS, WARN, check
from app.config import Settings
from app.rules import Area
from app.safety import ast_check, params
from app.safety.tokens import ScriptError, tokenize
from app.graph.spec import AS_OF, Spec, window_end_kind

_NUMBER_TYPES = {"INT", "BIGINT", "SMALLINT", "TINYINT", "DECIMAL", "NUMERIC", "FLOAT", "REAL", "MONEY",
                 "SMALLMONEY", "DOUBLE", "BIT"}
_DATEISH = re.compile(r"^\d{4}-?\d{2}-?\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?$")
_NUMERIC = re.compile(r"^[+-]?\d+(\.\d+)?$")


@dataclass
class Ctx:
    spec: Spec
    area: Area
    settings: Settings
    corpus: str

    @property
    def fn(self) -> str:
        return self.settings.periods.function.split(".")[-1]


def code_text(sql: str) -> str:
    """The script without comments (tokens joined by spaces); the raw text when it cannot be tokenized."""
    try:
        return " ".join(t.text for t in tokenize(sql))
    except ScriptError:
        return sql


def _norm(text: str) -> str:
    return re.sub(r"[\s\[\]]+", "", text or "").lower()


def _query_kind(name: str, spec: Spec) -> str:
    return spec.kind


# ── S01-S04: parameters and values ───────────────────────────────────────────────────────────────────────────────

def s01_parameters(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    out = []
    for q, sql in queries.items():
        want = ctx.area.params_for(ctx.spec.kind, sc=(q == "sc_drilldown"))
        problems = []
        for name, typ in want.items():
            if not params.can_bind(sql, name):
                problems.append(f"@{name} must be declared as 'DECLARE @{name} {typ} = default;' on one line")
                continue
            have = params.declared_type(sql, name)
            if have != re.sub(r"\s+", "", typ).upper():
                problems.append(f"@{name} is {have}, the dashboards bind it as {typ}")
            if params.declare_count(sql, name) != 1:
                problems.append(f"@{name} is declared {params.declare_count(sql, name)} times")
        if ctx.spec.kind != "trend":
            mode = ctx.settings.periods.mode_parameter
            if params.declare_count(sql, mode):
                problems.append(f"a {ctx.spec.kind} query has no @{mode}")
            if ctx.fn.lower() in code_text(sql).lower():
                problems.append(f"a {ctx.spec.kind} query does not read {ctx.fn}")
        out.append(check("S01", q, FAIL if problems else PASS, "parameters", "; ".join(problems)))
    return out


def _same_expr(a: str, b: str) -> bool:
    return re.sub(r"\s+", "", a or "").lower() == re.sub(r"\s+", "", b or "").lower()


def s02_no_fixed_dates(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    """Defaults worked out from today, and the rules' own defaults where the rules give them: a date range the
    request names belongs in a window (S15), never in a default such as DATEFROMPARTS(YEAR(GETDATE()), 2, 1)."""
    out = []
    for q, sql in queries.items():
        problems = [f"fixed date @{n} = {params.default_of(sql, n)}" for n in ctx.area.params_for("trend", sc=True)
                    if params.is_fixed_date(params.default_of(sql, n))]
        for n, want in ctx.area.parameter_defaults.items():
            have = params.default_of(sql, n)
            if have is not None and not params.is_fixed_date(have) and not _same_expr(have, want):
                problems.append(f"@{n} = {have}: keep the rules' default {want}")
        if problems and ctx.area.window.start:
            problems.append("a date range the request names is a window "
                            f"(@{ctx.area.window.start} / @{ctx.area.window.end}), never a parameter default")
        out.append(check("S02", q, FAIL if problems else PASS, "parameter defaults as the rules give them",
                         "; ".join(problems)))
    return out


def s03_as_of(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    if not ctx.area.as_of:
        return []
    want = " ".join(ctx.area.as_of.split()).lower()
    out = []
    for q, sql in queries.items():
        have = params.default_of(sql, "as_of")
        if have is None:
            out.append(check("S03", q, FAIL, "@as_of", f"declare: DECLARE @as_of DATE = {ctx.area.as_of};"))
        elif " ".join(have.split()).lower() != want:
            out.append(check("S03", q, FAIL, "@as_of", f"must be exactly: {ctx.area.as_of}; it is: {have}"))
        elif params.declare_count(sql, "as_of") != 1:
            out.append(check("S03", q, FAIL, "@as_of", "declare it once"))
        elif today := _today_outside_as_of(sql, ctx):
            out.append(check("S03", q, FAIL, "@as_of",
                             f"{', '.join(today)} is read outside the parameter defaults and @as_of: every 'today' is "
                             f"@as_of, which follows the dashboard's end date"))
        else:
            out.append(check("S03", q, PASS, "@as_of"))
    return out


#: SQL Server's functions that read the clock
_TODAY = re.compile(r"\b(GETDATE|GETUTCDATE|SYSDATETIME|SYSUTCDATETIME|SYSDATETIMEOFFSET|CURRENT_TIMESTAMP)\b", re.I)


def _today_outside_as_of(sql: str, ctx: Ctx) -> list[str]:
    """The clock functions read anywhere but in the dashboard parameters' defaults and in @as_of."""
    text = code_text(sql)
    for name in [*ctx.area.params_for("trend", sc=True), "as_of"]:
        text = re.sub(rf"DECLARE\s+@{re.escape(name)}\b[^;]*;", " ", text, flags=re.I)
    return sorted({m.upper() for m in _TODAY.findall(text)})


def s04_values(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    out = []
    for q, sql in queries.items():
        code = code_text(sql)
        problems = []
        for v in dict.fromkeys([*ctx.area.values, *ctx.spec.values]):     # the rules' values and the spec's new ones
            uses = [m.start() for m in re.finditer(rf"@{re.escape(v)}\b", code, re.I)]
            if not uses:
                continue
            decls = [m.start() for m in re.finditer(rf"DECLARE\s+@{re.escape(v)}\b", code, re.I)]
            if len(decls) != 1:
                problems.append(f"@{v} is used and declared {len(decls)} times (declare it once)")
            elif min(uses) < decls[0] + len("DECLARE "):
                problems.append(f"@{v} is used before its DECLARE")
        out.append(check("S04", q, FAIL if problems else PASS, "business values declared once", "; ".join(problems)))
    return out


# ── S05-S09: kind, periods, ids, filters, dates ──────────────────────────────────────────────────────────────────

def s05_kind(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    out = []
    for q, sql in queries.items():
        k = params.kind_of(code_text(sql), ctx.fn)
        ok = (k == "trend") == (ctx.spec.kind == "trend")
        out.append(check("S05", q, PASS if ok else FAIL, "query kind matches the spec",
                         "" if ok else f"the query reads as {k}, the spec is {ctx.spec.kind}"))
    return out


_MAXREC = re.compile(r"OPTION\s*\(\s*MAXRECURSION\s+0\s*\)\s*;?\s*$", re.I)


def s06_maxrecursion(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    out = []
    for q, sql in queries.items():
        code = code_text(sql)
        if ctx.fn.lower() not in code.lower():
            if q == "chart" and ctx.spec.kind == "trend":
                out.append(check("S06", q, FAIL, f"a trend reads its periods from {ctx.fn}",
                                 f"a trend chart's periods come from {ctx.settings.periods.function} "
                                 f"(the Periods CTE of the rules), so every period of the range is shown"))
            continue
        ok = bool(_MAXREC.search(code))
        out.append(check("S06", q, PASS if ok else FAIL, "OPTION (MAXRECURSION 0)",
                         "" if ok else f"the query reads {ctx.fn}: end it with OPTION (MAXRECURSION 0);"))
    return out


def _col(node: exp.Expression | None) -> str:
    return (node.name or "").lower() if isinstance(node, exp.Column) else ""


def s07_text_ids(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    ids = {i.lower() for i in ctx.area.text_ids}
    if not ids:
        return []
    out = []
    for q, sql in queries.items():
        parsed = ast_check.parse(sql)
        problems = []
        for tree in parsed.statements:
            for node in tree.find_all(exp.Cast, exp.TryCast, exp.Convert):
                if isinstance(node, exp.Convert):
                    target, value = node.this, node.expression
                else:
                    target, value = node.args.get("to"), node.this
                tname = str(target.this.name if isinstance(target, exp.DataType) and hasattr(target.this, "name")
                            else target).upper() if target is not None else ""
                if _col(value) in ids and tname in _NUMBER_TYPES:
                    problems.append(f"{_col(value)} is cast to {tname}")
            for cmp in tree.find_all(exp.EQ, exp.NEQ, exp.In):
                sides = [cmp.this] + ([cmp.expression] if not isinstance(cmp, exp.In) else cmp.expressions)
                if any(_col(s) in ids for s in sides) and any(
                        isinstance(s, exp.Literal) and not s.is_string for s in sides):
                    problems.append(f"{next(_col(s) for s in sides if _col(s) in ids)} is compared with a number")
        out.append(check("S07", q, FAIL if problems else PASS, "well ids stay text",
                         "; ".join(dict.fromkeys(problems)) + ("; compare ids as text" if problems else "")))
    return out


def s08_filters(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    markers = [_norm(m) for m in ctx.area.filter_markers]
    if not markers:
        return []
    out = []
    for q, sql in queries.items():
        problems = []
        whole = _norm(code_text(sql))
        missing = [m for m in ctx.area.filter_markers if _norm(m) not in whole]
        if missing:
            problems.append("the cluster and plant filter is missing (" + ", ".join(missing) + ")")
        parsed = ast_check.parse(sql)
        if parsed.query is not None:
            for cte in parsed.query.find_all(exp.CTE):
                joins_cluster = any((t.db or "").lower() == "ref" and (t.name or "").lower() == "cluster"
                                    for t in cte.this.find_all(exp.Table))
                if joins_cluster:
                    body = _norm(cte.this.sql(dialect="tsql"))
                    lacking = [m for m, n in zip(ctx.area.filter_markers, markers) if n not in body]
                    if lacking:
                        problems.append(f"CTE {cte.alias} joins [ref].[cluster] without the filter "
                                        f"({', '.join(lacking)})")
        out.append(check("S08", q, FAIL if problems else PASS, "cluster and plant filter", "; ".join(problems)))
    return out


#: Text clean-up around a column that still leaves it read through TRY_CAST: TRY_CAST(NULLIF(LTRIM(RTRIM(c)), '') ...)
_TEXT_WRAPPERS = (exp.Trim, exp.Nullif, exp.Paren)


def _read_safely(c: exp.Column) -> bool:
    node = c.parent
    while isinstance(node, _TEXT_WRAPPERS):
        node = node.parent
    return isinstance(node, exp.TryCast) or (isinstance(node, exp.Convert) and bool(node.args.get("safe")))


def s09_try_cast_dates(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    dates = {d.lower() for d in ctx.area.date_columns}
    if not dates:
        return []
    out = []
    for q, sql in queries.items():
        parsed = ast_check.parse(sql)
        bare = set()
        for tree in parsed.statements:
            for c in tree.find_all(exp.Column):
                if _col(c) not in dates:
                    continue
                if not _read_safely(c):
                    # a bare read is fine only when its table is a CTE that already cast it
                    if c.table and c.table.lower() not in ast_check.cte_names(tree) and _from_real_table(c, tree):
                        bare.add(_col(c))
        out.append(check("S09", q, WARN if bare else PASS, "text dates read with TRY_CAST",
                         ("read without TRY_CAST: " + ", ".join(sorted(bare))) if bare else ""))
    return out


def _from_real_table(c: exp.Column, tree: exp.Expression) -> bool:
    """True when the column's table alias names a real (three-part) table in the same SELECT."""
    select = c.find_ancestor(exp.Select)
    if select is None:
        return False
    for t in select.find_all(exp.Table):
        if (t.alias_or_name or "").lower() == c.table.lower() and t.args.get("db") is not None:
            return True
    return False


# ── S10-S14: same CTEs, known values, names, layouts ─────────────────────────────────────────────────────────────

def s10_same_ctes(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    out = []
    pairs = [("chart", "drilldown"), ("drilldown", "sc_drilldown")]
    for a, b in pairs:
        if a not in queries or b not in queries:
            continue
        ca, cb = ast_check.ctes(queries[a]), ast_check.ctes(queries[b])
        differ = sorted(n for n in set(ca) & set(cb) if ca[n] != cb[n])
        missing = sorted(n for n in ca if n not in cb) if a == "chart" else []
        detail = []
        if differ:
            detail.append(f"CTEs with the same name but different text: {', '.join(differ)} (copy them from the {a})")
        out.append(check("S10", b, FAIL if differ else PASS, f"repeats the {a}'s CTEs", "; ".join(detail)))
        if missing and not differ:
            out.append(check("S10", b, WARN, f"repeats the {a}'s CTEs",
                             f"the {a}'s CTEs {', '.join(missing)} are not in the {b}"))
    return out


def _string_value(node: exp.Expression) -> str | None:
    if isinstance(node, exp.National):
        return str(node.this)
    if isinstance(node, exp.Literal) and node.is_string:
        return str(node.this)
    return None


def _is_label(node: exp.Expression) -> bool:
    """A literal whose value becomes a shown label: a SELECT column, a VALUES row, or a THEN/ELSE result."""
    parent = node.parent
    if isinstance(parent, exp.Alias):
        return isinstance(parent.parent, exp.Select) and node.arg_key == "this"
    if isinstance(parent, exp.Select):
        return node.arg_key == "expressions"
    if isinstance(parent, exp.Tuple) and isinstance(parent.parent, exp.Values):
        return True
    if isinstance(parent, exp.If):
        return node.arg_key in ("true", "false")
    if isinstance(parent, exp.Case):
        return node.arg_key == "default"
    return False


def known(value: str, corpus: str) -> bool:
    v = value.strip().lower()
    if not v:
        return True
    return re.search(r"(?<![a-z0-9_])" + re.escape(v) + r"(?![a-z0-9_])", corpus) is not None


def _declared_names(tree: exp.Declare) -> set[str]:
    """The lower-case variable names a DECLARE statement declares (without @)."""
    names = set()
    for item in tree.expressions:
        targets = item.this if isinstance(item.this, list) else [item.this]
        names |= {str(t.name).lstrip("@").lower() for t in targets if t is not None}
    return names


def s11_known_values(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    labels = {m.name for m in ctx.spec.measures} | set(ctx.spec.categories)
    labels |= set(ctx.settings.company_types)
    dashboard = {n.lower() for n in ctx.area.params_for("trend", sc=True)} | {"as_of"}
    out = []
    for q, sql in queries.items():
        parsed = ast_check.parse(sql)
        unknown = []
        for tree in parsed.statements:
            if isinstance(tree, exp.Declare) and _declared_names(tree) <= dashboard:
                continue                                   # parameter defaults and @as_of: S01-S03 judge them
            in_declare = isinstance(tree, exp.Declare)
            for node in tree.find_all(exp.Literal, exp.National):
                value = _string_value(node)
                if value is None or len(value.strip()) < 2:
                    continue
                if _NUMERIC.match(value.strip()) or _DATEISH.match(value.strip()):
                    continue
                if not in_declare and _is_label(node) and value in labels:
                    continue                               # a value in any other DECLARE is a filter value
                if known(value, ctx.corpus):
                    continue
                unknown.append(value)
        unknown = list(dict.fromkeys(unknown))
        out.append(check("S11", q, FAIL if unknown else PASS, "text values come from the rules or the data",
                         ("not found in the rules, the request or the data: "
                          + ", ".join(repr(u) for u in unknown[:12])) if unknown else ""))
    return out


def s12_names(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    if "chart" not in queries:
        return []
    sql = queries["chart"]
    cols = ctx.settings.columns
    names = [m.name for m in ctx.spec.measures]
    if ctx.spec.kind in ("trend", "tile"):
        aliases = ast_check.final_aliases(sql)
        have = aliases[1:] if ctx.spec.kind == "trend" else aliases
        ok = have == names
        return [check("S12", "chart", PASS if ok else FAIL, "series names equal the spec's",
                      "" if ok else f"the chart's columns {have} must be exactly {names}")]
    if ctx.spec.categories:
        texts = set()
        for tree in ast_check.parse(sql).statements:
            texts |= {v for v in (_string_value(n) for n in tree.find_all(exp.Literal, exp.National)) if v}
        missing = [c for c in ctx.spec.categories if c not in texts]
        return [check("S12", "chart", FAIL if missing else PASS, "category names equal the spec's",
                      ("categories not written in the chart: " + ", ".join(missing)) if missing else "")]
    return [check("S12", "chart", PASS, f"categories come from the data ({cols.category})")]


def s13_drill_columns(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    c = ctx.settings.columns
    out = []
    for q in ("drilldown", "sc_drilldown"):
        if q not in queries:
            continue
        if q == "sc_drilldown":
            want = [c.period, c.parameter, c.company_type]
        elif ctx.spec.kind == "trend":
            want = [c.period, c.parameter]
        else:
            want = [c.parameter]
        have = ast_check.final_aliases(queries[q])[: len(want)]
        ok = have == want
        out.append(check("S13", q, PASS if ok else FAIL, "leading drilldown columns",
                         "" if ok else f"the first columns must be {want}; they are {have}"))
    return out


def s14_chart_layout(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    if "chart" not in queries:
        return []
    c = ctx.settings.columns
    aliases = ast_check.final_aliases(queries["chart"])
    if ctx.spec.kind == "status":
        ok = aliases == [c.category, c.value]
        detail = "" if ok else f"a status chart returns exactly [{c.category}], [{c.value}]; it returns {aliases}"
    elif ctx.spec.kind == "trend":
        ok = bool(aliases) and aliases[0] == c.parameter
        detail = "" if ok else f"a trend chart starts with [{c.parameter}]; it starts with {aliases[:1]}"
    else:
        ok, detail = bool(aliases), "" if aliases else "no columns"
    return [check("S14", "chart", PASS if ok else FAIL, "chart layout", detail)]


# ── S15: the window ──────────────────────────────────────────────────────────────────────────────────────────────

_ISO_IN_TEXT = re.compile(r"'(\d{4})-?(\d{2})-?(\d{2})'")


def _window_problem(sql: str, name: str, want: str) -> str:
    """What is wrong with the default of the window variable @name for the spec's fixed end ``want``."""
    have = params.default_of(sql, name) or ""
    kind = window_end_kind(want)
    if kind == AS_OF:
        return "" if _same_expr(have, "@" + AS_OF) else f"@{name} must be @{AS_OF}; it is {have}"
    if kind == "month_day":
        # a date named without a year: the year of the as-of date, never a year of its own
        ok = ("@" + AS_OF) in have.lower() and not _ISO_IN_TEXT.search(have)
        return "" if ok else (f"@{name} is {want} in the year of @{AS_OF} (for example "
                              f"DATEFROMPARTS(YEAR(@{AS_OF}), m, d)); it is {have}")
    dates = {"-".join(m) for m in _ISO_IN_TEXT.findall(have)}
    return "" if dates == {want} else f"@{name} must be '{want}' (the spec's window); it is {have}"


def s15_window(queries: dict[str, str], ctx: Ctx) -> list[dict]:
    """A window the spec asks for is built: its variables declared once, read by the query, and, for a fixed
    window, holding the spec's dates."""
    w, names = ctx.spec.window, ctx.area.window
    if w is None or not names.start or not names.end:
        return []
    out = []
    for q, sql in queries.items():
        text = code_text(sql)
        problems = []
        for name, end in ((names.start, w.start), (names.end, w.end)):
            n = params.declare_count(sql, name)
            if n != 1:
                problems.append(f"declare @{name} once (DECLARE @{name} DATE = ...;); it is declared {n} times"
                                if n else f"the spec has a {w.type} window: declare @{name} (DECLARE @{name} DATE = "
                                          f"...;) and count the records in it, as the rules' windows section says")
                continue
            if len(re.findall(rf"@{re.escape(name)}\b", text, re.I)) < 2:
                problems.append(f"@{name} is declared but never used: the window must replace the dashboard range "
                                f"in the placing condition (and in the periods of a trend)")
            if w.type == "fixed":
                problem = _window_problem(sql, name, end)
                if problem:
                    problems.append(problem)
        out.append(check("S15", q, FAIL if problems else PASS, f"the {w.type} window", "; ".join(problems)))
    return out


ALL: list[Callable[[dict[str, str], Ctx], list[dict]]] = [
    s01_parameters, s02_no_fixed_dates, s03_as_of, s04_values, s05_kind, s06_maxrecursion, s07_text_ids,
    s08_filters, s09_try_cast_dates, s10_same_ctes, s11_known_values, s12_names, s13_drill_columns,
    s14_chart_layout, s15_window,
]


def run_static(queries: dict[str, str], spec: Spec, area: Area, settings: Settings, corpus: str) -> list[dict[str, Any]]:
    ctx = Ctx(spec=spec, area=area, settings=settings, corpus=corpus)
    out: list[dict[str, Any]] = []
    for fn in ALL:
        try:
            out.extend(fn(queries, ctx))
        except Exception as exc:  # noqa: BLE001 - a check that breaks must not pass silently
            out.append(check(fn.__name__[:3].upper(), "all", FAIL, fn.__name__, f"the check could not run: {exc}"))
    return out
