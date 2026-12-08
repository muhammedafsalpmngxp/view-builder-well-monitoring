"""The planner's spec (design 8.2) and the code checks on it."""
from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ValidationError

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


class Spec(BaseModel):
    title: str = ""
    kind: str
    chartType: str = ""
    periodMode: str = ""
    cumulative: bool = False
    window: dict[str, Any] | None = None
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


def check_spec(raw: Any, area: Area, settings: Settings, outputs_limit: list[str] | None = None
               ) -> tuple[Spec | None, list[str]]:
    """The spec, normalized, or None with the reasons it is not acceptable."""
    if not isinstance(raw, dict):
        return None, ["The reply is not a JSON object."]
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
