"""Reading the agents' replies (design 8.3): the author's markers and the planner's and verifier's JSON."""
from __future__ import annotations

import pytest

from sqlviewbuilder.output.parse import ParseError, layout, parse_author, parse_json

REPLY = """=====CHART_SQL=====
SET NOCOUNT ON;
SELECT 1 AS [Parameter];
=====DRILLDOWN_SQL=====
SET NOCOUNT ON;
SELECT 1 AS [Period], 2 AS [Parameter];
=====META=====
{"xField": "Parameter", "yFields": ["A"], "chartType": "line", "changes": [], "notes": "ASSUMED: x"}
"""


def test_reads_each_requested_query_and_the_meta():
    queries, meta = parse_author(REPLY, ["chart", "drilldown"])
    assert queries == {"chart": "SET NOCOUNT ON;\nSELECT 1 AS [Parameter];",
                       "drilldown": "SET NOCOUNT ON;\nSELECT 1 AS [Period], 2 AS [Parameter];"}
    assert meta["xField"] == "Parameter" and meta["notes"] == "ASSUMED: x"


def test_think_blocks_code_fences_and_text_before_the_first_marker_are_dropped():
    wrapped = ("<think>plan: =====CHART_SQL===== is the marker</think>Here you go:\n"
               + REPLY.replace("SET NOCOUNT ON;\nSELECT 1 AS [Parameter];", "```sql\nSET NOCOUNT ON;\nSELECT 1 AS [Parameter];\n```"))
    queries, _meta = parse_author(wrapped, ["chart", "drilldown"])
    assert queries["chart"] == "SET NOCOUNT ON;\nSELECT 1 AS [Parameter];"


def test_reasoning_closed_without_an_opening_tag_is_dropped():
    queries, _ = parse_author("thinking about it...\n</think>\n" + REPLY, ["chart", "drilldown"])
    assert queries["chart"].startswith("SET NOCOUNT ON;")


def test_markers_tolerate_spaces_and_case():
    reply = REPLY.replace("=====CHART_SQL=====", "  ===== chart_sql =====  ")
    queries, _ = parse_author(reply, ["chart", "drilldown"])
    assert "chart" in queries


def test_the_atnm_vs_sc_query_when_requested():
    reply = REPLY.replace("=====META=====", "=====SC_DRILLDOWN_SQL=====\nSELECT 3 AS [Period];\n=====META=====")
    queries, _ = parse_author(reply, ["chart", "drilldown", "sc_drilldown"])
    assert queries["sc_drilldown"] == "SELECT 3 AS [Period];"


@pytest.mark.parametrize("reply, outputs, message", [
    (REPLY.replace("=====DRILLDOWN_SQL=====\nSET NOCOUNT ON;\nSELECT 1 AS [Period], 2 AS [Parameter];\n", ""),
     ["chart", "drilldown"], "DRILLDOWN_SQL"),
    (REPLY.replace("SET NOCOUNT ON;\nSELECT 1 AS [Period], 2 AS [Parameter];", "   "), ["chart", "drilldown"], "empty"),
    (REPLY.replace("=====META=====", "=====SC_DRILLDOWN_SQL=====\nSELECT 3;\n=====META====="), ["chart", "drilldown"],
     "SC_DRILLDOWN_SQL"),
    (REPLY + "=====CHART_SQL=====\nSELECT 2;\n", ["chart", "drilldown"], "twice"),
    (REPLY.split("=====META=====")[0], ["chart", "drilldown"], "META"),
    (REPLY.replace('"notes": "ASSUMED: x"}', '"notes": '), ["chart", "drilldown"], "META"),
    ("SELECT 1;", ["chart", "drilldown"], "CHART_SQL"),
])
def test_unusable_replies_say_what_is_wrong(reply, outputs, message):
    with pytest.raises(ParseError, match=message):
        parse_author(reply, outputs)


def test_layout_lists_the_markers_of_the_requested_queries_in_order():
    text = layout(["chart", "drilldown", "sc_drilldown"])
    assert text.index("=====CHART_SQL=====") < text.index("=====DRILLDOWN_SQL=====") < text.index(
        "=====SC_DRILLDOWN_SQL=====") < text.index("=====META=====")
    assert "SC_DRILLDOWN_SQL" not in layout(["chart", "drilldown"])


def test_a_reply_written_in_the_layout_is_read_back():
    lines, section = [], ""
    for line in layout(["chart", "drilldown"]).splitlines():
        if line.startswith("====="):
            section = line
            lines.append(line)
        elif line.strip():
            lines.append('{"xField": "Parameter"}' if "META" in section else "SELECT 1 AS [a];")
    queries, meta = parse_author("\n".join(lines), ["chart", "drilldown"])
    assert queries == {"chart": "SELECT 1 AS [a];", "drilldown": "SELECT 1 AS [a];"} and meta == {"xField": "Parameter"}


@pytest.mark.parametrize("text", [
    '{"verdict": "pass", "issues": []}',
    '```json\n{"verdict": "pass", "issues": []}\n```',
    '<think>{"no": 1}</think>Result: {"verdict": "pass", "issues": []} done.',
])
def test_parse_json_finds_the_object(text):
    assert parse_json(text) == {"verdict": "pass", "issues": []}


@pytest.mark.parametrize("text", ["", "no json here", "[1, 2]", '{"verdict": "pass", '])
def test_parse_json_refuses_what_is_not_one_object(text):
    with pytest.raises(ParseError):
        parse_json(text)
