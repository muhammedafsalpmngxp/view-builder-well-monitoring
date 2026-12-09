"""The planner's spec (design 8.2) and the code checks on it."""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from pydantic import BaseModel, ValidationError, model_validator

from app.config import Settings
from app.rules import Area

KINDS = ("trend", "status", "tile")
AGGREGATES = ("count_distinct", "avg", "pct", "difference", "zero")
#: Aggregates whose value equals the number of drilldown rows.
COUNTED = ("count_distinct",)
#: a value name: a plain snake_case identifier, declared as @name
VALUE_NAME = re.compile(r"[a-z_][a-z0-9_]*")


class Measure(BaseModel):
    name: str
    rule: str = ""
    placingDate: str = ""
    aggregate: str = "count_distinct"


#: the kinds of window: counted back or ahead from the as-of date, or fixed calendar dates the request names
WINDOW_TYPES = ("back", "ahead", "fixed")
#: the as-of date as one end of a fixed window ("since March 2026")
AS_OF = "as_of"
_FULL_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_MONTH_DAY = re.compile(r"\d{2}-\d{2}")


class Window(BaseModel):
    """A date range the request fixes instead of the dashboard's range (the rules' windows section).

    back / ahead: ``months`` or ``days`` counted from the as-of date.
    fixed: ``start`` and ``end``, each 'YYYY-MM-DD', 'MM-DD' (a date named without a year: the year of the as-of
    date) or 'as_of'.
    """
    type: str = ""
    months: int | None = None
    days: int | None = None
    start: str = ""
    end: str = ""

    @model_validator(mode="before")
    @classmethod
    def _older_shape(cls, raw: Any) -> Any:
        # the first spec shape: {"anchor": "as_of", "direction": "ahead" | "back", "months": n}
        if isinstance(raw, dict) and not raw.get("type") and raw.get("direction"):
            raw = {k: v for k, v in raw.items() if k not in ("anchor", "direction")} | {"type": raw["direction"]}
        return raw


def _window_end(value: str) -> tuple[str, date | None] | None:
    """('full' | 'month_day' | 'as_of', the date) for a fixed window's end, None when it is not one of them."""
    value = value.strip()
    if value.lower() == AS_OF:
        return AS_OF, None
    try:
        if _FULL_DATE.fullmatch(value):
            return "full", date.fromisoformat(value)
        if _MONTH_DAY.fullmatch(value):
            return "month_day", date.fromisoformat("2000-" + value)      # 2000 is a leap year: 02-29 is a date
    except ValueError:
        return None
    return None


def window_end_kind(value: str) -> str:
    found = _window_end(value)
    return found[0] if found else ""


def check_window(w: Window) -> list[str]:
    """The reasons the window cannot be built; normalizes it in place."""
    w.type = (w.type or "").strip().lower()
    if w.type not in WINDOW_TYPES:
        return [f"window.type must be one of {', '.join(WINDOW_TYPES)}; got '{w.type}'."]
    if w.type in ("back", "ahead"):
        given = [n for n in ("months", "days") if getattr(w, n) is not None]
        if len(given) != 1:
            return [f"window: a '{w.type}' window gives exactly one of months or days."]
        if getattr(w, given[0]) < 1:
            return [f"window.{given[0]} must be 1 or more."]
        w.start = w.end = ""
        return []
    w.months = w.days = None
    errors, ends = [], []
    for name in ("start", "end"):
        value = getattr(w, name).strip()
        setattr(w, name, value.lower() if value.lower() == AS_OF else value)
        found = _window_end(value)
        if found is None:
            errors.append(f"window.{name} must be 'YYYY-MM-DD', 'MM-DD' (no year: the year of the as-of date) or "
                          f"'{AS_OF}'; got '{value}'.")
        ends.append(found)
    if errors:
        return errors
    (k1, d1), (k2, d2) = ends
    if k1 == AS_OF and k2 == AS_OF:
        return ["window: a fixed window needs at least one date of its own."]
    if k1 == k2 and d1 > d2:
        return [f"window: start {w.start} is after end {w.end}. A range across a year end needs the years."]
    return []


class Spec(BaseModel):
    title: str = ""
    kind: str
    chartType: str = ""
    periodMode: str = ""
    cumulative: bool = False
    window: Window | None = None
    population: str = ""
    measures: list[Measure]
    categories: list[str] = []
    values: dict[str, float] = {}
    outputs: list[str] = ["chart", "drilldown"]
    drilldownColumns: list[str] = []
    tables: list[str] = []
    assumptions: list[str] = []

    @property
    def wants_sc(self) -> bool:
        return "sc_drilldown" in self.outputs

    def measure(self, name: str) -> Measure | None:
        return next((m for m in self.measures if m.name.lower() == name.lower()), None)

    def counted(self, name: str) -> bool:
        m = self.measure(name)
        return m is not None and m.aggregate in COUNTED


def _years_named(w: Window, request: str | None) -> list[str]:
    """A fixed window's year must come from the request: a year the planner guessed (the current one, for 'March to
    June') would be built into the SQL and go stale. Without the request there is nothing to compare."""
    if request is None or w.type != "fixed":
        return []
    errors = []
    for name in ("start", "end"):
        value = getattr(w, name)
        if window_end_kind(value) == "full" and value[:4] not in request:
            errors.append(f"window.{name} {value}: the request names no year {value[:4]}; write 'MM-DD' "
                          f"('{value[5:]}'), which is the year of the as-of date.")
    return errors


def check_spec(raw: Any, area: Area, settings: Settings, outputs_limit: list[str] | None = None,
               request: str | None = None) -> tuple[Spec | None, list[str]]:
    """The spec, normalized, or None with the reasons it is not acceptable. With the request, a fixed window's
    years are checked against it."""
    if not isinstance(raw, dict):
        return None, ["The reply is not a JSON object."]
    if isinstance(raw.get("window"), dict) and not raw["window"]:
        raw = {**raw, "window": None}
    try:
        spec = Spec.model_validate(raw)
    except ValidationError as exc:
        return None, [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()][:10]
    errors: list[str] = []
    spec.kind = spec.kind.strip().lower()
    if spec.kind not in KINDS:
        errors.append(f"kind must be one of {', '.join(KINDS)}; got '{spec.kind}'.")
    if spec.kind == "trend":
        spec.periodMode = (spec.periodMode or "monthly").strip().lower()
        if spec.periodMode not in settings.periods.modes:
            errors.append(f"periodMode must be one of {', '.join(settings.periods.modes)}; got '{spec.periodMode}'.")
    else:
        spec.periodMode = ""
    if not spec.measures:
        errors.append("measures is empty: name at least one series, figure or the status Value.")
    names = [m.name.strip() for m in spec.measures]
    if any(not n for n in names):
        errors.append("every measure needs a name.")
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        errors.append("measure names repeat: " + ", ".join(dupes) + ".")
    for m in spec.measures:
        m.name = m.name.strip()
        m.aggregate = (m.aggregate or "count_distinct").strip().lower()
        if m.aggregate not in AGGREGATES:
            errors.append(f"measure '{m.name}': aggregate must be one of {', '.join(AGGREGATES)}.")
    extra_tables = sorted({t for t in spec.tables if t.lower() not in area.table_set})
    if extra_tables:
        errors.append("tables not in this subject's rules: " + ", ".join(extra_tables)
                      + f". Allowed: {', '.join(area.tables)}.")
    # the rules' values, or a new one the rules call for (a window length, a threshold): a snake_case name that is
    # not a dashboard parameter, whose defaults the rules fix
    reserved = {p.lower() for p in area.params_for("trend", sc=True)} | {"as_of"}
    bad_names = sorted(n for n in spec.values if not VALUE_NAME.fullmatch(n))
    if bad_names:
        errors.append("value names must be lower-case snake_case: " + ", ".join(bad_names) + ".")
    clash = sorted(n for n in spec.values if n.lower() in reserved and n not in bad_names)
    if clash:
        errors.append("values may not reuse a dashboard parameter: " + ", ".join(clash) + ".")
    if spec.window is not None:
        errors += check_window(spec.window) or _years_named(spec.window, request)
    outputs = [o.strip().lower() for o in spec.outputs] or ["chart", "drilldown"]
    for must in ("chart", "drilldown"):
        if must not in outputs:
            outputs.append(must)
    bad = [o for o in outputs if o not in area.outputs_allowed()]
    if bad:
        errors.append(f"outputs {', '.join(bad)} are not allowed for this subject "
                      f"(allowed: {', '.join(area.outputs_allowed())}).")
    if outputs_limit:
        limit = {o.lower() for o in outputs_limit} | {"chart", "drilldown"}
        outputs = [o for o in outputs if o in limit]
    spec.outputs = [o for o in ("chart", "drilldown", "sc_drilldown") if o in outputs]
    spec.categories = [c.strip() for c in spec.categories if c and c.strip()]
    return (None, errors) if errors else (spec, [])
