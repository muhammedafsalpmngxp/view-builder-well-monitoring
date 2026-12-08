"""The cache for one area: load it (building it when missing, old or changed) and slice it for the prompts
(design 11.4): the schema block with values, the names-only block, the known-values corpus, the first cluster."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app import observability as log
from app.cache import store
from app.cache.builder import Builder, RunSql
from app.config import Config
from app.rules import Area


@dataclass
class CacheData:
    folder: Path | None = None
    structure: dict[str, Any] = field(default_factory=lambda: {"tables": {}, "functions": []})
    profiles: dict[str, Any] = field(default_factory=dict)
    hints: str = ""
    functions: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def tables(self) -> set[str]:
        return set(self.structure.get("tables", {}))

    @property
    def empty(self) -> bool:
        return not self.structure.get("tables")


def load(folder: Path) -> CacheData:
    if not store.is_complete(folder):
        return CacheData()
    return CacheData(
        folder=folder,
        structure=store.read_json(folder / store.STRUCTURE) or {"tables": {}, "functions": []},
        profiles=(store.read_json(folder / store.PROFILES) or {}).get("tables", {}),
        hints=(folder / store.HINTS).read_text(encoding="utf-8") if (folder / store.HINTS).exists() else "",
        functions=(folder / store.FUNCTIONS).read_text(encoding="utf-8") if (folder / store.FUNCTIONS).exists() else "",
        meta=store.read_json(folder / store.META) or {},
    )


def live_fingerprint(builder: Builder, area: Area) -> str:
    """The structure fingerprint read from the catalog only (no profile queries): cheap."""
    tables = [t.lower() for t in area.tables]
    cols = builder.columns(tables)
    pks = builder.primary_keys(tables)
    fks = builder.foreign_keys(tables)
    objects = builder.objects(tables)
    for t, cl in cols.items():
        for c in cl:
            c["pk"] = c["name"].lower() in pks.get(t, set())
    sigs = [builder.function_signature(f) for f in area.table_functions]
    structure = {"tables": {t: {"object": objects.get(t, ("TABLE", None))[0], "columns": cols[t],
                                "fks": fks.get(t, [])} for t in tables if t in cols},
                 "functions": sigs}
    return store.fingerprint(structure)


def ensure(cfg: Config, area: Area, run: RunSql | None = None, force: bool = False) -> CacheData:
    """The area's cache, built when missing, older than max_age_hours or (when the database is reachable) when the
    structure changed. Without database settings an existing cache is used as it is."""
    folder = store.cache_dir(cfg, area.tables)
    db_ready = cfg.env.db.ready or run is not None
    if not db_ready:
        data = load(folder)
        if data.empty:
            log.warn("No cache and no database settings: the agents get no table structure. Set the database in "
                     ".env and run `python main.py cache build`.")
        else:
            log.info(f"cache: using {folder.name} (no database settings to refresh it)")
        return data
    builder = Builder(cfg, run)
    rebuild = force or not store.is_fresh(folder, cfg.settings.cache.max_age_hours)
    reason = "forced" if force else "missing or older than the age limit"
    if not rebuild:
        try:
            now = live_fingerprint(builder, area)
            old = (folder / store.FINGERPRINT).read_text(encoding="utf-8").strip()
            if now != old:
                rebuild, reason = True, "the table structure changed"
        except Exception as exc:  # noqa: BLE001 - a fresh cache is still usable
            log.warn(f"cache: structure check skipped ({exc})")
    if rebuild:
        log.info(f"cache: building ({reason})")
        builder.build(area.tables, area.table_functions, area.date_columns, folder, cluster=area)
    else:
        log.info(f"cache: {folder.name} is current")
    return load(folder)


# ── slices for the prompts ───────────────────────────────────────────────────────────────────────────────────────

def _short(v: Any, limit: int) -> str:
    s = " ".join(str(v).split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _column_note(p: dict[str, Any] | None, values: int, chars: int) -> str:
    if not p:
        return ""
    parts: list[str] = []
    vals, distinct = p.get("values"), p.get("distinct")
    if vals and values > 0:
        shown = [_short(v, chars) for v, _n in vals[:values]]
        if distinct is not None and distinct <= len(shown):
            parts.append(f"{distinct} value{'s' if distinct != 1 else ''}: " + ", ".join(shown))
        else:
            parts.append(f"{distinct if distinct is not None else '?'} values, most common: " + ", ".join(shown))
    if p.get("min") is not None:
        lo, hi = _short(p["min"], 30), _short(p["max"], 30)
        parts.append((f"{lo} … {hi}" if lo != hi else f"always {lo}") + (" (as dates)" if p.get("as_date") else ""))
    rows, empty = p.get("rows") or 0, p.get("empty") or 0
    if rows and empty:
        parts.append("always empty" if empty == rows else (f"{round(100 * empty / rows)}% empty"
                                                             if empty * 100 >= rows * 20 else ""))
    return " | ".join(x for x in parts if x)


def schema_block(cache: CacheData, area: Area, cfg: Config, with_values: bool = True) -> str:
    """The area's tables, each column with its values or range (design 11.4), under the size budget: values are
    trimmed first, never columns."""
    cs = cfg.settings.cache
    steps = [cs.prompt_values, 8, 4, 2, 0] if with_values else [0]
    text = ""
    for values in steps:
        text = _render(cache, area, cfg, values, cs.prompt_value_chars, with_values)
        if len(text) <= cs.prompt_budget_chars:
            break
    return text


def _render(cache: CacheData, area: Area, cfg: Config, values: int, chars: int, with_values: bool) -> str:
    db = cfg.allowlist.database
    out: list[str] = []
    for table in [t.lower() for t in area.tables]:
        t = cache.structure.get("tables", {}).get(table)
        schema, name = table.split(".", 1)
        if t is None:
            out.append(f"TABLE {table}  -> [{db}].[{schema}].[{name}]  (not in the cache)\n")
            continue
        prof = cache.profiles.get(table, {})
        rows = next((p.get("table_rows") for p in prof.values() if p.get("table_rows") is not None), None)
        head = f"TABLE {table}  -> [{db}].[{schema}].[{name}]"
        if with_values and rows is not None:
            head += f"  ({rows:,} rows)"
        if t.get("object") == "VIEW":
            head += "  (view)"
        out.append(head)
        for c in t["columns"]:
            line = f"  - {c['name']} {c['type']}{'' if c['nullable'] else ' NOT NULL'}{' PK' if c['pk'] else ''}"
            if with_values:
                note = _column_note(prof.get(c["name"].lower()), values, chars)
                if note:
                    line += f" | {note}"
            out.append(line)
        for fk in t.get("fks", []):
            out.append(f"  FK: {fk}")
        out.append("")
    if cache.functions.strip():
        out.append("TABLE FUNCTIONS")
        out += [f"  {line}" for line in cache.functions.strip().splitlines()]
        out.append("")
    if with_values and values > 0 and cache.hints.strip():      # the hints are values: the last trim drops them
        out.append(cache.hints.strip())
    return "\n".join(out).strip() + "\n"


def corpus(cache: CacheData, area: Area, rules_text: str, request: str, extra: list[str] | None = None) -> str:
    """Lower-cased text the known-values check (S11) searches: the rules, the request, the cached values of the
    area's tables and the value hints."""
    parts = [rules_text, request, cache.hints, *(extra or [])]
    for table in [t.lower() for t in area.tables]:
        for p in cache.profiles.get(table, {}).values():
            parts += [str(v) for v, _n in p.get("values", [])]
    return "\n".join(parts).lower()


def first_value(cache: CacheData, column_path: str) -> str:
    """The first (alphabetical) non-blank cached value of 'schema.table.column', or ''."""
    if not column_path or column_path.count(".") < 2:
        return ""
    schema, table, column = column_path.lower().split(".", 2)
    p = cache.profiles.get(f"{schema}.{table}", {}).get(column, {})
    vals = sorted(str(v).strip() for v, _n in p.get("values", []) if str(v).strip())
    return vals[0] if vals else ""


def test_cluster(cache: CacheData, area: Area) -> str:
    """The cluster for the one-cluster test run: the one the most records use (the cache's ranking, built from the
    area's cluster_key and cluster_used_in), else the most frequent cached name, then the first by name (case
    ignored). '' when the cache has none."""
    for name, n in cache.meta.get("cluster_ranked") or []:
        if str(name).strip() and int(n or 0) > 0:
            return str(name).strip()
    path = area.cluster_names
    if not path or path.count(".") < 2:
        return ""
    schema, table, column = path.lower().split(".", 2)
    p = cache.profiles.get(f"{schema}.{table}", {}).get(column, {})
    vals = [(str(v).strip(), int(n or 0)) for v, n in p.get("values", []) if str(v).strip()]
    return min(vals, key=lambda x: (-x[1], x[0].casefold(), x[0]))[0] if vals else ""


def distinct_count(cache: CacheData, column_path: str) -> int:
    if not column_path or column_path.count(".") < 2:
        return 0
    schema, table, column = column_path.lower().split(".", 2)
    return int(cache.profiles.get(f"{schema}.{table}", {}).get(column, {}).get("distinct") or 0)
