"""planner (LLM, design 8.2): the request becomes a spec. One retry with the errors, then the run stops."""
from __future__ import annotations

from app import observability as log
from app.graph import prompts
from app.graph.nodes._common import Deps, area_of, dumps
from app.output.parse import ParseError, parse_json
from app.graph.spec import check_spec


def _parameters(area) -> str:
    groups = [g for g in area.parameters if g != "sc" or area.sc]
    return "; ".join(f"{g}: " + ", ".join(f"@{n} {t}" for n, t in area.parameters[g].items()) for g in groups)


def run(state: dict, deps: Deps) -> dict:
    cfg, area = deps.cfg, area_of(state)
    limit = state.get("outputs_limit") or []
    outputs = [o for o in area.outputs_allowed() if not limit or o in limit or o in ("chart", "drilldown")]
    system = prompts.system("planner", state["rules_text"])
    user = prompts.message("planner_request", REQUEST=state["request"], AREA=area.title or area.name,
                           OUTPUTS=", ".join(outputs), PARAMETERS=_parameters(area), SCHEMA=state["schema_names"])
    history: list[tuple[str, str]] = []
    errors: list[str] = []
    for _ in range(1 + cfg.settings.budget.planner_retries):
        reply = deps.llm.chat("planner", system, user, history=history or None)
        try:
            spec, errors = check_spec(parse_json(reply.text), area, cfg.settings, limit, request=state["request"])
        except ParseError as exc:
            spec, errors = None, [f"The reply is not one JSON object: {exc}."]
        if spec is not None:
            for a in spec.assumptions:
                log.info(a)
            log.panel("spec", dumps(spec.model_dump()), "cyan")
            return {"spec": spec.model_dump(), "planner_error": "",
                    "_summary": f"{spec.kind} · {len(spec.measures)} measure(s) · outputs {', '.join(spec.outputs)}"}
        log.warn("planner: " + "; ".join(errors))
        history += [("assistant", reply.text),
                    ("user", prompts.message("planner_retry", ERRORS="\n".join(f"- {e}" for e in errors)))]
    msg = "The planner's spec could not be used: " + "; ".join(errors)
    return {"stop_reason": "planner_failed", "planner_error": msg, "error": msg, "_summary": msg, "_status": "stop"}
