"""router (code, then LLM only when needed): which subject (domain/index.yaml area) the request is about.

1. The caller named one (--area, the API's "area"): used as it is.
2. The request's keywords name exactly one: used, no model call.
3. No keyword, or a tie (settings router.use_llm): one small model call. It reads the request and one line per
   subject (never a rules file) and may answer only a listed name or "none". Code checks the answer: anything else
   gets router.reformat retries, then the run stops. "none" stops the run.

The answer is only a subject name: load_context then loads that subject's rules files and tables, as before."""
from __future__ import annotations

from typing import Any

from app import observability as log
from app import rules
from app.graph import prompts
from app.graph.nodes._common import Deps
from app.output.parse import ParseError, parse_json


def _stop(message: str) -> dict[str, Any]:
    return {"stop_reason": "no_rules", "error": message, "_summary": message, "_status": "stop"}


def _chosen(name: str, source: str, why: str = "") -> dict[str, Any]:
    log.info(f"subject: {name} ({source}{': ' + why if why else ''})")
    return {"area": name, "area_source": source, "area_why": why, "_summary": f"{name} · from {source}"}


def _answer(text: str, allowed: list[str]) -> tuple[str, str]:
    """(name or "none", why) from the model's reply; ParseError when it is not one allowed name."""
    raw = parse_json(text)
    if not isinstance(raw, dict) or not isinstance(raw.get("area"), str):
        raise ParseError('the object needs "area": a subject name or "none"')
    name, why = raw["area"].strip().lower(), str(raw.get("why") or "").strip()
    if name != "none" and name not in allowed:
        raise ParseError(f"'{raw['area']}' is not one of the subjects")
    return name, why


def run(state: dict, deps: Deps) -> dict:
    request, hint = state.get("request", ""), (state.get("area_hint") or "").strip()
    if hint:
        try:
            return _chosen(rules.area(hint.lower()).name, "chosen")
        except rules.NoRules as exc:
            return _stop(str(exc))

    winners = rules.keyword_winners(request)
    if len(winners) == 1:
        return _chosen(winners[0], "keywords")

    if not deps.cfg.settings.router.use_llm:
        try:
            rules.pick_area(request)                       # raises with the usual "names no subject" message
        except rules.NoRules as exc:
            return _stop(str(exc))

    allowed = winners or sorted(rules.index().areas)       # a tie: only the tied subjects
    subjects = rules.subjects_text(allowed)
    system = prompts.plain("router")
    user = prompts.message("router_request", REQUEST=request, SUBJECTS=subjects)
    history: list[tuple[str, str]] = []
    error = ""
    for _ in range(1 + deps.cfg.settings.router.reformat):
        reply = deps.llm.chat("router", system, user, history=history or None)
        try:
            name, why = _answer(reply.text, allowed)
        except ParseError as exc:
            error = str(exc)
            log.warn(f"router: {error}")
            history += [("assistant", reply.text),
                        ("user", prompts.message("router_retry", ERROR=error, SUBJECTS=subjects))]
            continue
        if name == "none":
            return _stop(f"The request names no subject ({why or 'the model found none that fits'}). "
                         f"Subjects with rules: {', '.join(allowed)}. Name one with --area.")
        return _chosen(name, "llm", why)
    return _stop(f"The subject could not be decided ({error}). Subjects with rules: {', '.join(allowed)}. "
                 "Name one with --area.")
