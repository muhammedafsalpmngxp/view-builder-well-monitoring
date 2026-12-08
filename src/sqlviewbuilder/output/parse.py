"""Reading the agents' replies (design 8.3).

The SQL author answers in marker sections (the same markers as TWise's viewbuild, plus one for the ATNM vs SC query):

    =====CHART_SQL=====            the chart query
    =====DRILLDOWN_SQL=====        the drilldown query
    =====SC_DRILLDOWN_SQL=====     the ATNM vs SC drilldown, only when asked for
    =====META=====                 one JSON object

The planner and the verifier answer with one JSON object. Reasoning blocks (<think>...</think>) and code fences are
dropped first. Anything unusable raises ParseError with a message the agent can act on.
"""
from __future__ import annotations

import json
import re
from typing import Any

#: query name -> marker word
MARKERS = {"chart": "CHART_SQL", "drilldown": "DRILLDOWN_SQL", "sc_drilldown": "SC_DRILLDOWN_SQL"}
META = "META"
_PLACEHOLDER = {"chart": "<the chart query>", "drilldown": "<the drilldown query>",
                "sc_drilldown": "<the ATNM vs SC drilldown query>"}
_MARKER_LINE = re.compile(r"^[ \t]*=+[ \t]*([A-Za-z_]+)[ \t]*=+[ \t]*$", re.M)
_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE_LINE = re.compile(r"^[ \t]*```[A-Za-z0-9_-]*[ \t]*$", re.M)


class ParseError(ValueError):
    """The reply cannot be used; the message says why."""


def marker(word: str) -> str:
    return f"====={word}====="


def strip_wrappers(text: str) -> str:
    """The reply without reasoning blocks and code-fence lines."""
    text = _THINK.sub("", text or "")
    close = text.lower().rfind("</think>")
    if close >= 0:                                      # reasoning whose opening tag was not sent
        text = text[close + len("</think>"):]
    return _FENCE_LINE.sub("", text)


def layout(outputs: list[str]) -> str:
    """The reply layout for the requested queries, in the order the parser reads them."""
    lines = []
    for name in MARKERS:
        if name in outputs:
            lines += [marker(MARKERS[name]), _PLACEHOLDER[name]]
    lines += [marker(META), '<one JSON object: {"xField": ..., "yFields": [...], "chartType": ..., '
                            '"changes": [...], "notes": ...}>']
    return "\n".join(lines)


def parse_author(text: str, outputs: list[str]) -> tuple[dict[str, str], dict[str, Any]]:
    """The requested queries and the META object of an author reply."""
    body = strip_wrappers(text)
    found = list(_MARKER_LINE.finditer(body))
    words = {v: k for k, v in MARKERS.items()}
    sections: dict[str, str] = {}
    for i, m in enumerate(found):
        word = m.group(1).upper()
        if word != META and word not in words:
            continue
        if word in sections:
            raise ParseError(f"the marker {marker(word)} appears twice.")
        end = found[i + 1].start() if i + 1 < len(found) else len(body)
        sections[word] = body[m.end():end].strip()
    for name in outputs:
        word = MARKERS[name]
        if word not in sections:
            raise ParseError(f"no {marker(word)} section: write the {name} query after that marker line.")
        if not sections[word]:
            raise ParseError(f"the {marker(word)} section is empty.")
    for word, name in words.items():
        if word in sections and name not in outputs:
            raise ParseError(f"the {marker(word)} section was not asked for: leave it out.")
    if META not in sections:
        raise ParseError(f"no {marker(META)} section: end the reply with that marker line and one JSON object.")
    try:
        meta = parse_json(sections[META])
    except ParseError as exc:
        raise ParseError(f"the {marker(META)} section is not one JSON object ({exc})") from None
    return {name: sections[MARKERS[name]] for name in MARKERS if name in outputs}, meta


def parse_json(text: str) -> dict[str, Any]:
    """The one JSON object in a reply (the first one, when there is text around it)."""
    body = strip_wrappers(text).strip()
    if not body:
        raise ParseError("the reply is empty")
    try:
        value = json.loads(body)
    except json.JSONDecodeError:
        start = body.find("{")
        if start < 0:
            raise ParseError("the reply holds no JSON object") from None
        try:
            value, _end = json.JSONDecoder().raw_decode(body, start)
        except json.JSONDecodeError as exc:
            raise ParseError(f"the JSON cannot be read: {exc.msg} at character {exc.pos}") from None
    if not isinstance(value, dict):
        raise ParseError("the reply is JSON but not one object")
    return value
