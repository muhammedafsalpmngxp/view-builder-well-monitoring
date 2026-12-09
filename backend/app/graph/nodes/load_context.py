"""load_context (code, design 8.1): the area, its rules, the cache slice, the known-values corpus and the test runs."""
from __future__ import annotations

from app import rules
from app import observability as log
from app.cache import context
from app.graph.nodes._common import Deps

CLUSTER = "{CLUSTER}"


def run(state: dict, deps: Deps) -> dict:
    cfg = deps.cfg
    try:
        # the router has already chosen the subject; without it (a direct call) the old keyword pick applies
        area = (rules.area(state["area"]) if state.get("area")
                else rules.pick_area(state.get("request", ""), state.get("area_hint", "")))
        text = rules.rules_text(area)
    except rules.NoRules as exc:
        return {"stop_reason": "no_rules", "error": str(exc), "_summary": str(exc), "_status": "stop"}
    try:
        cache = deps.load_cache(area)
    except Exception as exc:  # noqa: BLE001 - the cache needs the database; the reason goes to the person
        msg = f"The cache could not be loaded: {exc}"
        return {"area": area.name, "stop_reason": "db_error", "error": msg, "_summary": msg, "_status": "stop"}

    # the validator's table list: the area's tables the cache knows (all of them when there is no cache yet)
    tables_ok = [t for t in area.tables if cache.empty or t.lower() in cache.tables]
    missing = sorted(set(area.tables) - set(tables_ok))
    if missing:
        log.warn("tables of the rules that the cache does not have: " + ", ".join(missing))

    cluster = context.test_cluster(cache, area)
    test_runs = []
    for t in cfg.settings.test_runs:
        values = dict(t.set)
        if any(CLUSTER in v for v in values.values()):
            if not cluster:
                log.warn(f"test run '{t.name}' skipped: the cache has no {area.cluster_names} value")
                continue
            values = {k: v.replace(CLUSTER, cluster.replace("'", "''")) for k, v in values.items()}
        test_runs.append({"name": t.name, "for": list(t.for_), "set": values})

    schema = context.schema_block(cache, area, cfg)
    return {
        "area": area.name,
        "rules_text": text,
        "schema_block": schema,
        "schema_names": context.schema_block(cache, area, cfg, with_values=False),
        "known_corpus": context.corpus(cache, area, text, state.get("request", "")),
        "test_runs": test_runs,
        "tables_ok": tables_ok,
        "cluster_count": context.distinct_count(cache, area.cluster_names),
        "_summary": f"area {area.name} · {len(area.files)} rules file(s) · {len(tables_ok)} tables · "
                    f"schema {len(schema):,} chars · {len(test_runs)} test runs",
    }
