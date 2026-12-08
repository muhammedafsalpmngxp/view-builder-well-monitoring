"""Assemble the full queries from the FLAF prompt file (templates A-E, fragments and variants) and run them through
the platform's own viewbuild gate and static inspection (app/features/viewbuild/sqlscript.py), a sqlglot T-SQL parse,
and the known-values check against the business charts' SQL (scratch copy) with an empty request."""
import os
import re
import sys

RUNTIME = r"D:\Afsal\projects\well-monitoring-git\well_monitoring\smartops\services\python\agent_runtime"
MD = r"D:\Afsal\projects\well-monitoring-git\well_monitoring\smartops\docs\viewbuild-glossary\flaf.md"
OUT = r"C:\Users\muham\AppData\Local\Temp\claude\s\580266737925\scratchpad\flaf-assembled"
CORPUS = r"C:\Users\muham\AppData\Local\Temp\claude\s\580266737925\scratchpad\corpus.txt"
sys.path.insert(0, RUNTIME)

from app.features.viewbuild import sqlscript  # noqa: E402
from app.features.viewbuild import checks  # noqa: E402
import sqlglot  # noqa: E402

text = open(MD, encoding="utf-8").read()
blocks = re.findall(r"```sql\n(.*?)```", text, re.S)
corpus = open(CORPUS, encoding="utf-8").read()


def find(pred):
    hits = [b for b in blocks if pred(b)]
    assert len(hits) == 1, (len(hits), [h[:60] for h in hits])
    return hits[0]


def head(b):
    return b.startswith("SET NOCOUNT ON")


a_chart = find(lambda b: head(b) and "MeasureRows" in b and "SeriesRows" not in b)
b_chart = find(lambda b: head(b) and "SeriesRows" in b)
c_chart = find(lambda b: head(b) and "CategoryRows" in b)
d_chart = find(lambda b: head(b) and "RigSequenceRows" in b)
e_chart = find(lambda b: head(b) and "IssuedWells" in b)
a_tail = find(lambda b: b.startswith("PlantDisplay AS"))
b_tail = find(lambda b: b.startswith("DrillRows AS") and "series_order" in b)
c_tail = find(lambda b: b.startswith("DrillRows AS") and "c.[sort_order]" in b)
d_tail = find(lambda b: b.startswith("SELECT\n    v.[Parameter]") and "PlannedWells" in b)
e_tail = find(lambda b: b.startswith("SELECT\n    v.[Parameter]") and "IssuedWells" in b)
pending = find(lambda b: b.startswith("MeasureRows AS") and "[planned_flaf_date] AS [period_date]" in b)
issued = find(lambda b: b.startswith("MeasureRows AS") and "[flaf_issue_date] AS [period_date]" in b)
eng = find(lambda b: b.startswith("EngTasks AS"))
snapshot = find(lambda b: b.startswith("SnapshotRows AS"))
bands = find(lambda b: b.startswith("Bands AS"))

plant_display = a_tail.split(",\nDrillRows AS")[0]


def cut(sql, marker):
    parts = sql.split(marker)
    assert len(parts) == 2, (marker, len(parts))
    return parts[0], marker + parts[1]


queries = {}
kinds = {}

# Template A and its fragments
a_prefix, a_final = cut(a_chart, "\nSELECT\n    p.[period_label]            AS [Parameter],")
a_ctes_before_measure, _ = cut(a_prefix, ",\nMeasureRows AS")
queries["A-chart"] = a_chart
queries["A-drill"] = a_prefix.rstrip() + ",\n" + a_tail

late_actual = "[Actual - Total Nos of FLAF's issued less than 90 days prior to scheduled 'Rig on Location']"
late_plan = "[Plan - Total Nos of FLAF's issued less than 90 days prior to scheduled 'Rig on Location']"
pend_actual = "[Actual - Nos of FLAF's pending to be issued having scheduled 'Rig on Location' less than 90 days away]"
pend_plan = "[Plan - Nos of FLAF's pending to be issued having scheduled 'Rig on Location' less than 90 days away]"
queries["Pending-chart"] = (a_ctes_before_measure.rstrip() + ",\n" + pending.rstrip() + a_final) \
    .replace(late_actual, pend_actual).replace(late_plan, pend_plan)
issued_final = re.sub(r"\n    0\s+AS \[Plan - [^\n]+", "", a_final).replace(late_actual, "[Actual - Issued (Nos)]")
queries["Issued-chart"] = a_ctes_before_measure.rstrip() + ",\n" + issued.rstrip() + issued_final

# Template A over a look-ahead window (7.11)
AS_OF = "DECLARE @as_of     DATE = CASE WHEN @end_date < CAST(GETDATE() AS DATE) THEN @end_date ELSE CAST(GETDATE() AS DATE) END;"
win = queries["Pending-chart"].replace(
    AS_OF, AS_OF + "\nDECLARE @lookahead_months INT = 4;\nDECLARE @window_start DATE = @as_of;\n"
                   "DECLARE @window_end DATE = DATEADD(MONTH, @lookahead_months, @as_of);")
for old, new in [("fn_GetPeriods](@start_date, @end_date, @mode)", "fn_GetPeriods](@window_start, @window_end, @mode)"),
                 ("[period_start] < @start_date THEN @start_date", "[period_start] < @window_start THEN @window_start"),
                 ("[period_end]   > @end_date   THEN @end_date", "[period_end]   > @window_end   THEN @window_end"),
                 ("SELECT 1, @start_date, @end_date, 'Total'", "SELECT 1, @window_start, @window_end, 'Total'")]:
    assert old in win, old
    win = win.replace(old, new)
queries["A-window-chart"] = win

# Template B
b_prefix, _ = cut(b_chart, "\nSELECT\n    p.[period_label]")
queries["B-chart"] = b_chart
queries["B-drill"] = b_prefix.rstrip() + ",\n" + plant_display + ",\n" + b_tail

# Template C
c_prefix, _ = cut(c_chart, "\nSELECT\n    c.[category]")
queries["C-chart"] = c_chart
queries["C-drill"] = c_prefix.rstrip() + ",\n" + plant_display + ",\n" + c_tail
kinds["C-chart"] = kinds["C-drill"] = "status"

# Template D (year to date, look-ahead)
d_prefix, _ = cut(d_chart, ",\nCounts AS")
queries["D-chart"] = d_chart
queries["D-drill"] = d_prefix.rstrip() + ",\n" + plant_display + "\n" + d_tail
D_AS_OF = "DECLARE @as_of DATE = CASE WHEN @end_date < CAST(GETDATE() AS DATE) THEN @end_date ELSE CAST(GETDATE() AS DATE) END;"
look = d_chart.replace(D_AS_OF, D_AS_OF + "\nDECLARE @lookahead_months INT = 4;\n"
                                          "DECLARE @window_end DATE = DATEADD(MONTH, @lookahead_months, @as_of);")
assert "rs.[seq_rig_on_date] BETWEEN @start_date AND @end_date" in look
queries["D-lookahead-chart"] = look.replace("rs.[seq_rig_on_date] BETWEEN @start_date AND @end_date",
                                            "rs.[seq_rig_on_date] BETWEEN @as_of AND @window_end")
for k in ("D-chart", "D-drill", "D-lookahead-chart"):
    kinds[k] = "status"

# Template E (tile)
e_prefix, _ = cut(e_chart, "\nSELECT\n    CAST(ROUND(AVG")
queries["E-chart"] = e_chart
queries["E-drill"] = e_prefix.rstrip() + ",\n" + plant_display + "\n" + e_tail
kinds["E-chart"] = kinds["E-drill"] = "status"

# Engineering population in Template A (17.3)
periods_part, _ = cut(a_prefix, ",\nFlafWells AS")
eng_actual = "[Actual - FLAFs pending for review & action > 10 days from receipt of FLAF from client]"
eng_plan = "[Plan - FLAFs pending for review & action > 10 days from receipt of FLAF from client]"
assert "DECLARE @lead_days INT  = 90;" in periods_part
queries["Engineering-chart"] = (periods_part.replace("DECLARE @lead_days INT  = 90;", "DECLARE @action_days INT = 10;")
                                .rstrip() + ",\n" + eng.rstrip() + a_final
                                ).replace(late_actual, eng_actual).replace(late_plan, eng_plan)

# Period-end state (17.4)
queries["Snapshot-chart"] = a_ctes_before_measure.rstrip() + ",\n" + snapshot

# Bands of days to action (17.5): status header + engineering facts + bands + the Template C style final select
c_head, _ = cut(c_chart, "\n;WITH FlafWells AS")
eng_facts, _ = cut(eng, ",\nMeasureRows AS")
assert "DECLARE @lead_days INT  = 90;" in c_head
queries["Bands-chart"] = (c_head.replace("DECLARE @lead_days INT  = 90;", "DECLARE @action_days INT = 10;")
                          + "\n;WITH " + eng_facts.rstrip() + ",\n" + bands.rstrip() + "\n"
                          "SELECT\n    b.[category]                AS [Category],\n"
                          "    COUNT(DISTINCT r.[well_id]) AS [Value]\n"
                          "FROM Bands b\nLEFT JOIN CategoryRows r\n    ON r.[sort_order] = b.[sort_order]\n"
                          "GROUP BY b.[sort_order], b.[category]\nORDER BY b.[sort_order];\n")
kinds["Bands-chart"] = "status"


def unknown_values(sql):
    seen = {}
    for m in checks._LITERAL.finditer(checks._COMMENTS.sub(" ", sql)):
        v = m.group(1).replace("''", "'").strip().strip("%").strip()
        if len(v) < 2 or checks._is_number(v) or checks._is_date(v) or v.lower() in seen:
            continue
        seen[v.lower()] = v
    return [v for k, v in seen.items() if k not in corpus]


os.makedirs(OUT, exist_ok=True)
params_trend = ["start_date", "end_date", "mode", "cluster", "plant"]
params_status = ["start_date", "end_date", "cluster", "plant"]
bad = 0
lines = []
for name, sql in queries.items():
    open(os.path.join(OUT, name + ".sql"), "w", encoding="utf-8").write(sql)
    problems = []
    ref = sqlscript.refusal(sql, "AlTasnimBI")
    if ref:
        problems.append("gate: " + ref)
    ins = sqlscript.inspect(sql, "fn_GetPeriods")
    if ins.errors:
        problems.append("parse: " + "; ".join(ins.errors))
    if ins.result_selects != 1 or not ins.last_is_result:
        problems.append(f"result selects={ins.result_selects} last_is_result={ins.last_is_result}")
    if ins.periods_without_maxrecursion:
        problems.append("periods read without MAXRECURSION")
    kind = sqlscript.kind_of(sql, periods_function="fn_GetPeriods", mode_parameter="mode")
    want_kind = kinds.get(name, "trend")
    if kind != want_kind:
        problems.append(f"kind {kind}, expected {want_kind}")
    for p in (params_trend if want_kind == "trend" else params_status):
        if not sqlscript.can_bind(sql, p):
            problems.append(f"@{p} not bindable")
    for p in ("start_date", "end_date"):
        if sqlscript.is_fixed_date(sqlscript.default_of(sql, p)):
            problems.append(f"@{p} has a fixed default")
    try:
        sqlglot.parse(sql, read="tsql", error_level=sqlglot.ErrorLevel.RAISE)
        glot = "ok"
    except Exception as exc:  # noqa: BLE001
        glot = "sqlglot: " + str(exc).splitlines()[0][:160]
        problems.append(glot)
    unknown = unknown_values(sql) if name.endswith("chart") else \
        [v for v in unknown_values(sql) if v.lower() not in queries.get(name.replace("drill", "chart"), "").lower()]
    status = "OK" if not problems else "PROBLEMS"
    bad += bool(problems)
    lines.append(f"{name:20s} kind={kind:6s} {status} | sqlglot {glot} | unknown text values: "
                 + (", ".join(unknown) if unknown else "none"))
    for p in problems:
        lines.append("    - " + p)
lines.append("assembled files in " + OUT)
open(os.path.join(OUT, "_report.txt"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
sys.exit(1 if bad else 0)
