"""R01-R15: checks on the real results, per test filter set (design 8.7). FAIL goes back to the author."""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from app.checks.model import FAIL, PASS, WARN, check
from app.config import Settings
from app.graph.spec import Spec

Result = dict[str, Any]          # columns, rows, total_rows, result_sets, ms, error, truncated


@dataclass
class RowCtx:
    spec: Spec
    settings: Settings
    runs: dict[str, dict[str, Result]]                  # query -> run name -> result
    periods: dict[str, list[str] | None] = field(default_factory=dict)   # run name -> fn_GetPeriods labels
    cluster_count: int = 0

    @property
    def cols(self):
        return self.settings.columns


def _num(v: Any) -> float:
    if v is None or v == "":
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return float("nan")


def _idx(res: Result, name: str) -> int | None:
    try:
        return res["columns"].index(name)
    except (KeyError, ValueError):
        return None


def chart_values(res: Result, ctx: RowCtx) -> dict[tuple[str, str], float]:
    """(period label or '', series / category / figure) -> value."""
    c = ctx.cols
    out: dict[tuple[str, str], float] = {}
    rows, cols = res.get("rows", []), res.get("columns", [])
    if ctx.spec.kind == "trend":
        p = _idx(res, c.parameter)
        if p is None:
            return out
        for r in rows:
            for i, name in enumerate(cols):
                if i != p:
                    out[(str(r[p]), name)] = _num(r[i])
    elif ctx.spec.kind == "status":
        ci, vi = _idx(res, c.category), _idx(res, c.value)
        if ci is None or vi is None:
            return out
        for r in rows:
            out[("", str(r[ci]))] = out.get(("", str(r[ci])), 0.0) + _num(r[vi])
    else:
        if rows:
            for i, name in enumerate(cols):
                out[("", name)] = _num(rows[0][i])
    return out


def _close(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= max(tol, tol * max(abs(a), abs(b)))


# ── the checks ───────────────────────────────────────────────────────────────────────────────────────────────────

def r01_r02(ctx: RowCtx) -> list[dict]:
    out = []
    for q, by_run in ctx.runs.items():
        for run, res in by_run.items():
            if res.get("error"):
                out.append(check("R01", q, FAIL, "runs without error", res["error"][:600], run))
                continue
            slow = res.get("ms", 0) > ctx.settings.limits.slow_seconds * 1000
            out.append(check("R01", q, WARN if slow else PASS, "runs without error",
                             f"slow: {res.get('ms', 0) / 1000:.1f} s" if slow else f"{res.get('ms', 0):,} ms", run))
            n = res.get("result_sets", 0)
            out.append(check("R02", q, PASS if n == 1 else FAIL, "exactly one result set",
                             "" if n == 1 else f"{n} result sets", run))
    return out


def r03_r06_chart(ctx: RowCtx) -> list[dict]:
    out = []
    c = ctx.cols
    names = [m.name for m in ctx.spec.measures]
    for run, res in ctx.runs.get("chart", {}).items():
        if res.get("error"):
            continue
        cols, rows = res.get("columns", []), res.get("rows", [])
        if ctx.spec.kind == "status":
            ok = cols == [c.category, c.value]
            out.append(check("R03", "chart", PASS if ok else FAIL, "chart columns",
                             "" if ok else f"must be exactly {[c.category, c.value]}; they are {cols}", run))
            if ok and ctx.spec.categories:
                have = list(dict.fromkeys(str(r[0]) for r in rows))
                same = have == ctx.spec.categories
                out.append(check("R04", "chart", PASS if same else FAIL, "categories equal the spec's",
                                 "" if same else f"categories {have}, the spec lists {ctx.spec.categories}", run))
        elif ctx.spec.kind == "trend":
            ok = bool(cols) and cols[0] == c.parameter
            out.append(check("R03", "chart", PASS if ok else FAIL, "chart columns",
                             "" if ok else f"must start with [{c.parameter}]; they are {cols}", run))
            same = cols[1:] == names
            out.append(check("R04", "chart", PASS if same else FAIL, "series equal the spec's",
                             "" if same else f"series {cols[1:]}, the spec has {names}", run))
            want = ctx.periods.get(run)
            if want is not None and ok:
                labels = [str(r[0]) for r in rows]
                okp = labels == want
                out.append(check("R05", "chart", PASS if okp else FAIL, "every period of the range, in order",
                                 "" if okp else _diff_labels(labels, want), run))
            elif ok:
                out.append(check("R05", "chart", WARN, "every period of the range, in order",
                                 "not checked: the periods function's labels could not be read for this run", run))
        else:
            ok = len(rows) == 1
            out.append(check("R03", "chart", PASS if ok else FAIL, "a tile is one row",
                             "" if ok else f"{len(rows)} rows", run))
            same = cols == names
            out.append(check("R04", "chart", PASS if same else FAIL, "figures equal the spec's",
                             "" if same else f"figures {cols}, the spec has {names}", run))
        values = chart_values(res, ctx)
        empty = not rows or all(v == 0 for v in values.values())
        out.append(check("R06", "chart", WARN if empty else PASS, "the chart has data",
                         ("no rows" if not rows else "every value is 0") if empty else f"{len(rows)} rows", run))
    return out


def _diff_labels(have: list[str], want: list[str]) -> str:
    missing = [w for w in want if w not in have]
    extra = [h for h in have if h not in want]
    parts = [f"{len(have)} labels, fn_GetPeriods gives {len(want)}"]
    if missing:
        parts.append("missing " + ", ".join(missing[:6]))
    if extra:
        parts.append("unexpected " + ", ".join(extra[:6]))
    if not missing and not extra:
        parts.append("the order differs")
    return "; ".join(parts)


def r07_r10_drilldown(ctx: RowCtx) -> list[dict]:
    out = []
    c = ctx.cols
    drill = ctx.runs.get("drilldown", {})
    for run, res in drill.items():
        chart = ctx.runs.get("chart", {}).get(run)
        if res.get("error") or not chart or chart.get("error"):
            continue
        values = chart_values(chart, ctx)
        series = {s for _p, s in values}
        labels = {p for p, _s in values}
        pi, ri = _idx(res, c.parameter), _idx(res, c.period)
        if pi is None:
            out.append(check("R07", "drilldown", FAIL, "drilldown [Parameter] values", f"no [{c.parameter}] column",
                             run))
            continue
        params = [str(r[pi]) for r in res["rows"]]
        unknown = sorted(set(params) - series)
        out.append(check("R07", "drilldown", FAIL if unknown else PASS, "drilldown [Parameter] values",
                         ("not a chart series/category: " + ", ".join(unknown[:8])) if unknown else "", run))
        if ctx.spec.kind == "trend":
            if ri is None:
                out.append(check("R08", "drilldown", FAIL, "drilldown [Period] values", f"no [{c.period}] column",
                                 run))
            else:
                bad = sorted({str(r[ri]) for r in res["rows"]} - labels)
                out.append(check("R08", "drilldown", FAIL if bad else PASS, "drilldown [Period] values",
                                 ("not a chart label: " + ", ".join(bad[:8])) if bad else "", run))
        if res.get("truncated"):
            out.append(check("R15", "drilldown", WARN, "drilldown complete",
                             f"cut at {len(res['rows']):,} of {res['total_rows']:,} rows: counts not compared", run))
        else:
            out.extend(_r09(ctx, res, values, pi, ri, run))
        dupes = sum(n - 1 for n in Counter(tuple(map(str, r)) for r in res["rows"]).values() if n > 1)
        out.append(check("R10", "drilldown", WARN if dupes else PASS, "no repeated drilldown rows",
                         f"{dupes} repeated rows" if dupes else "", run))
    return out


def _r09(ctx: RowCtx, res: Result, values: dict[tuple[str, str], float], pi: int, ri: int | None,
         run: str) -> list[dict]:
    counts: Counter = Counter()
    for r in res["rows"]:
        period = str(r[ri]) if (ctx.spec.kind == "trend" and ri is not None) else ""
        counts[(period, str(r[pi]))] += 1
    wrong = []
    for (period, name), value in values.items():
        measure = name if ctx.spec.kind != "status" else (ctx.spec.measures[0].name if ctx.spec.measures else "")
        if not ctx.spec.counted(measure):
            continue
        have = counts.get((period, name), 0)
        if math.isnan(value):
            wrong.append(f"{(period + ' / ') if period else ''}{name}: the chart value is not a number")
        elif abs(have - value) > 1e-9:
            wrong.append(f"{(period + ' / ') if period else ''}{name}: chart {value:g}, drilldown {have} rows")
    return [check("R09", "drilldown", FAIL if wrong else PASS, "drilldown rows equal the chart value",
                  ("; ".join(wrong[:8]) + (f"; and {len(wrong) - 8} more" if len(wrong) > 8 else "")) if wrong
                  else "", run)]


def r11_r12_sc(ctx: RowCtx) -> list[dict]:
    out = []
    c = ctx.cols
    types = ctx.settings.company_types
    for run, res in ctx.runs.get("sc_drilldown", {}).items():
        chart = ctx.runs.get("chart", {}).get(run)
        if res.get("error") or not chart or chart.get("error"):
            continue
        cols = res["columns"]
        want = [c.period, c.parameter, c.company_type]
        if cols[:3] != want or len(cols) < 4:
            out.append(check("R11", "sc_drilldown", FAIL, "ATNM vs SC layout",
                             f"columns must start {want} and hold a measure; they are {cols}", run))
            continue
        groups: dict[tuple[str, str], list[list[Any]]] = {}
        for r in res["rows"]:
            groups.setdefault((str(r[0]), str(r[1])), []).append(r)
        bad = [f"{k[0]} / {k[1]}: {[str(r[2]) for r in g]}" for k, g in groups.items()
               if [str(r[2]) for r in g] != types]
        out.append(check("R11", "sc_drilldown", FAIL if bad else PASS, "ATNM vs SC layout",
                         ("each period and series needs exactly " + " then ".join(types) + "; " + "; ".join(bad[:5]))
                         if bad else "", run))
        values = chart_values(chart, ctx)
        tol = ctx.settings.limits.amount_tolerance
        wrong = []
        for (period, name), g in groups.items():
            key = (period if ctx.spec.kind == "trend" else "", name)
            if key in values:
                total = sum(_num(r[3]) for r in g)
                if not _close(total, values[key], tol):
                    wrong.append(f"{period} / {name}: {types[0]} + {types[-1]} = {total:g}, chart {values[key]:g}")
        out.append(check("R12", "sc_drilldown", FAIL if wrong else PASS, "the split adds up to the chart value",
                         "; ".join(wrong[:6]), run))
    return out


def r13_r14_sanity(ctx: RowCtx) -> list[dict]:
    out = []
    chart = ctx.runs.get("chart", {})
    base = chart.get("default")
    if not base or base.get("error"):
        return out
    base_v = chart_values(base, ctx)
    counted = {m.name for m in ctx.spec.measures if ctx.spec.counted(m.name)}

    def is_counted(name: str) -> bool:
        return name in counted or (ctx.spec.kind == "status" and bool(counted))

    one = chart.get("one_cluster")
    if one and not one.get("error"):
        one_v = chart_values(one, ctx)
        above = [f"{(p + ' / ') if p else ''}{s}: {v:g} > {base_v.get((p, s), 0):g}" for (p, s), v in one_v.items()
                 if is_counted(s) and v > base_v.get((p, s), 0) + 1e-9]
        keys = [k for k in base_v if is_counted(k[1])]
        base_has_data = any(base_v[k] for k in keys)
        one_empty = all(not one_v.get(k, 0) for k in keys)
        if above:
            out.append(check("R13", "chart", WARN, "a one-cluster run is never above the unfiltered run",
                             "; ".join(above[:6]), "one_cluster"))
        elif base_has_data and one_empty:
            out.append(check("R13", "chart", WARN, "the cluster filter keeps the cluster's records",
                             f"the one-cluster run has no data although the unfiltered run has: either the filter "
                             f"removes every record, or the test cluster has none (the filter was not proven)",
                             "one_cluster"))
        else:
            keys = [k for k in base_v if is_counted(k[1])]
            same = keys and all(abs(one_v.get(k, 0) - base_v[k]) < 1e-9 for k in keys) and any(base_v[k] for k in keys)
            if same and ctx.cluster_count > 1:
                out.append(check("R13", "chart", WARN, "the cluster filter changes the numbers",
                                 "the one-cluster run equals the unfiltered run everywhere: the filter seems to "
                                 "have no effect", "one_cluster"))
            else:
                out.append(check("R13", "chart", PASS, "the cluster filter behaves", "", "one_cluster"))
    total = chart.get("total")
    if total and not total.get("error") and ctx.spec.kind == "trend":
        total_v = chart_values(total, ctx)
        over = []
        for (_p, s), v in total_v.items():
            if not is_counted(s):
                continue
            summed = sum(bv for (bp, bs), bv in base_v.items() if bs == s)
            if v > summed + 1e-9:
                over.append(f"{s}: total {v:g} > sum of periods {summed:g}")
        out.append(check("R14", "chart", WARN if over else PASS, "the total is not above the sum of the periods",
                         "; ".join(over[:6]), "total"))
    return out


def run_rows(ctx: RowCtx) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for fn in (r01_r02, r03_r06_chart, r07_r10_drilldown, r11_r12_sc, r13_r14_sanity):
        try:
            out.extend(fn(ctx))
        except Exception as exc:  # noqa: BLE001 - a check that breaks must not pass silently
            out.append(check("R00", "all", FAIL, fn.__name__, f"the check could not run: {exc}"))
    return out
