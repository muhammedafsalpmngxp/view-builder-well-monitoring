"""Builds the cache for an area's tables (design 11.3), in Ask Data's file format.

Only catalog reads (INFORMATION_SCHEMA, sys.*) and profile SELECTs this module writes itself, each sent through
db.connection.run_query, which refuses anything but SET NOCOUNT ON / DECLARE / one SELECT and always rolls back.
Secret-looking and hidden columns are left out here, so they never reach a cache file or a prompt.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

from app import observability as log
from app.cache import store
from app.config import Config, get_config
from app.db.connection import QueryResult, run_query

RunSql = Callable[[str, int], QueryResult]

_TEXT = {"char", "varchar", "nchar", "nvarchar"}
_NUMBER = {"tinyint", "smallint", "int", "bigint", "decimal", "numeric", "float", "real", "money", "smallmoney"}
_DATE = {"date", "datetime", "datetime2", "smalldatetime", "datetimeoffset", "time"}
LONG_TEXT = 400
_HINT_SUFFIXES = ("name", "code", "description", "desc", "label", "status", "type")


def q(name: str) -> str:
    """A [bracketed] name."""
    return "[" + str(name).replace("]", "]]") + "]"


def lit(text: str) -> str:
    """An N'...' literal."""
    return "N'" + str(text).replace("'", "''") + "'"


def kind_of(dtype: str, maxlen: Any) -> str:
    d = (dtype or "").lower()
    if d in ("text", "ntext"):
        return "long"
    if d in _TEXT:
        return "long" if maxlen in (-1, None) or (isinstance(maxlen, int) and maxlen > LONG_TEXT) else "text"
    if d in _NUMBER:
        return "number"
    if d in _DATE:
        return "date"
    if d == "bit":
        return "bit"
    return "other"


def type_text(dtype: str, maxlen: Any, precision: Any = None, scale: Any = None) -> str:
    d = (dtype or "").lower()
    if d in _TEXT or d in ("binary", "varbinary"):
        return f"{d}(max)" if maxlen == -1 else (f"{d}({maxlen})" if maxlen else d)
    if d in ("decimal", "numeric") and precision is not None:
        return f"{d}({precision},{scale or 0})"
    return d


class Builder:
    def __init__(self, cfg: Config | None = None, run: RunSql | None = None):
        self.cfg = cfg or get_config()
        self._run = run or (lambda sql, max_rows: run_query(sql, max_rows=max_rows, cfg=self.cfg))
        self.database = self.cfg.allowlist.database
        markers = [m.lower() for m in self.cfg.allowlist.secret_markers]
        hidden = {h.lower() for h in self.cfg.allowlist.hidden_columns}
        self._markers, self._hidden = markers, hidden

    # ── helpers ──────────────────────────────────────────────────────────────────────────────────────────────────

    def run(self, sql: str, max_rows: int = 100000) -> QueryResult:
        res = self._run(sql, max_rows)
        if res.error:
            raise RuntimeError(res.error)
        return res

    def hidden(self, schema: str, table: str, column: str) -> bool:
        c = column.lower()
        if any(m in c for m in self._markers):
            return True
        return (f"{schema}.{table}.{column}".lower() in self._hidden or f"{table}.{column}".lower() in self._hidden
                or c in self._hidden)

    def three_part(self, table: str) -> str:
        schema, name = table.split(".", 1)
        return f"{q(self.database)}.{q(schema)}.{q(name)}"

    # ── catalog ──────────────────────────────────────────────────────────────────────────────────────────────────

    def columns(self, tables: list[str]) -> dict[str, list[dict[str, Any]]]:
        names = ", ".join(lit(t.lower()) for t in tables)
        res = self.run(
            "SET NOCOUNT ON;\n"
            "SELECT c.TABLE_SCHEMA, c.TABLE_NAME, c.COLUMN_NAME, c.DATA_TYPE, c.CHARACTER_MAXIMUM_LENGTH,\n"
            "       c.NUMERIC_PRECISION, c.NUMERIC_SCALE, c.IS_NULLABLE, c.ORDINAL_POSITION\n"
            "FROM INFORMATION_SCHEMA.COLUMNS c\n"
            f"WHERE LOWER(c.TABLE_SCHEMA) + N'.' + LOWER(c.TABLE_NAME) IN ({names})\n"
            "ORDER BY c.TABLE_SCHEMA, c.TABLE_NAME, c.ORDINAL_POSITION;")
        out: dict[str, list[dict[str, Any]]] = {}
        for sch, tbl, col, dtype, maxlen, prec, scale, nullable, _pos in res.rows:
            if self.hidden(sch, tbl, col):
                continue
            out.setdefault(f"{sch}.{tbl}".lower(), []).append({
                "name": col, "type": type_text(dtype, maxlen, prec, scale), "kind": kind_of(dtype, maxlen),
                "nullable": nullable == "YES", "pk": False})
        return out

    def primary_keys(self, tables: list[str]) -> dict[str, set[str]]:
        names = ", ".join(lit(t.lower()) for t in tables)
        res = self.run(
            "SET NOCOUNT ON;\n"
            "SELECT s.name, o.name, c.name\n"
            "FROM sys.indexes i\n"
            "JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id\n"
            "JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id\n"
            "JOIN sys.objects o ON o.object_id = i.object_id\n"
            "JOIN sys.schemas s ON s.schema_id = o.schema_id\n"
            f"WHERE i.is_primary_key = 1 AND LOWER(s.name) + N'.' + LOWER(o.name) IN ({names});")
        out: dict[str, set[str]] = {}
        for sch, tbl, col in res.rows:
            if not self.hidden(sch, tbl, col):
                out.setdefault(f"{sch}.{tbl}".lower(), set()).add(col.lower())
        return out

    def foreign_keys(self, tables: list[str]) -> dict[str, list[str]]:
        names = ", ".join(lit(t.lower()) for t in tables)
        res = self.run(
            "SET NOCOUNT ON;\n"
            "SELECT s.name, t.name, c.name, rs.name, rt.name, rc.name\n"
            "FROM sys.foreign_key_columns k\n"
            "JOIN sys.objects t ON t.object_id = k.parent_object_id\n"
            "JOIN sys.schemas s ON s.schema_id = t.schema_id\n"
            "JOIN sys.columns c ON c.object_id = k.parent_object_id AND c.column_id = k.parent_column_id\n"
            "JOIN sys.objects rt ON rt.object_id = k.referenced_object_id\n"
            "JOIN sys.schemas rs ON rs.schema_id = rt.schema_id\n"
            "JOIN sys.columns rc ON rc.object_id = k.referenced_object_id AND rc.column_id = k.referenced_column_id\n"
            f"WHERE LOWER(s.name) + N'.' + LOWER(t.name) IN ({names})\n"
            f"  AND LOWER(rs.name) + N'.' + LOWER(rt.name) IN ({names});")
        out: dict[str, list[str]] = {}
        for fs, ft, fc, ts, tt, tc in res.rows:
            if self.hidden(fs, ft, fc) or self.hidden(ts, tt, tc):
                continue
            out.setdefault(f"{fs}.{ft}".lower(), []).append(f"{fc} -> {ts}.{tt}.{tc}")
        return out

    def objects(self, tables: list[str]) -> dict[str, tuple[str, int | None]]:
        """schema.table -> (TABLE or VIEW, catalog row count or None for a view). No table is scanned."""
        names = ", ".join(lit(t.lower()) for t in tables)
        res = self.run(
            "SET NOCOUNT ON;\n"
            "SELECT s.name, o.name, o.type_desc,\n"
            "       (SELECT SUM(p.rows) FROM sys.partitions p WHERE p.object_id = o.object_id AND p.index_id IN (0, 1))\n"
            "FROM sys.objects o\n"
            "JOIN sys.schemas s ON s.schema_id = o.schema_id\n"
            f"WHERE o.type IN ('U', 'V') AND LOWER(s.name) + N'.' + LOWER(o.name) IN ({names});")
        out: dict[str, tuple[str, int | None]] = {}
        for sch, name, type_desc, rows in res.rows:
            kind = "VIEW" if "VIEW" in str(type_desc).upper() else "TABLE"
            out[f"{sch}.{name}".lower()] = (kind, int(rows) if rows is not None and kind == "TABLE" else None)
        return out

    def function_signature(self, function: str) -> dict[str, Any]:
        """{"name", "parameters": [[name, type]], "columns": [[name, type]]} of a table function."""
        res = self.run(
            "SET NOCOUNT ON;\n"
            "SELECT N'p' AS [part], p.name, TYPE_NAME(p.user_type_id), p.max_length, p.parameter_id\n"
            f"FROM sys.parameters p WHERE p.object_id = OBJECT_ID({lit(function)}) AND p.parameter_id > 0\n"
            "UNION ALL\n"
            "SELECT N'c', c.name, TYPE_NAME(c.user_type_id), c.max_length, c.column_id\n"
            f"FROM sys.columns c WHERE c.object_id = OBJECT_ID({lit(function)})\n"
            "ORDER BY 1 DESC, 5;")
        sig: dict[str, Any] = {"name": function, "parameters": [], "columns": []}
        for part, name, typ, maxlen, _ in res.rows:
            t = type_text(typ, int(maxlen) // (2 if str(typ).lower().startswith("n") else 1)
                          if maxlen not in (None, -1) and str(typ).lower() in _TEXT else maxlen)
            (sig["parameters"] if part == "p" else sig["columns"]).append([name, t])
        return sig

    # ── profiles ─────────────────────────────────────────────────────────────────────────────────────────────────

    def profile(self, table: str, cols: list[dict[str, Any]], rows: int | None,
                date_columns: set[str]) -> dict[str, dict[str, Any]]:
        cs = self.cfg.settings.cache
        sample = cs.sample_rows
        names = ", ".join(q(c["name"]) for c in cols)
        source = f"(SELECT TOP ({sample}) {names} FROM {self.three_part(table)}) AS p"
        exprs = ["COUNT_BIG(1)"]
        for c in cols:
            col, kind = f"p.{q(c['name'])}", c["kind"]
            as_date = kind == "text" and c["name"].lower() in date_columns
            exprs.append(f"SUM(CASE WHEN {col} IS NULL THEN 0 ELSE 1 END)")
            exprs.append(f"COUNT_BIG(DISTINCT {col})" if kind in ("text", "number", "date", "bit") else "NULL")
            if kind in ("number", "date"):
                exprs += [f"MIN({col})", f"MAX({col})"]
            elif as_date:
                exprs += [f"MIN(TRY_CAST({col} AS DATE))", f"MAX(TRY_CAST({col} AS DATE))"]
            else:
                exprs += ["NULL", "NULL"]
        res = self.run("SET NOCOUNT ON;\nSELECT " + ",\n       ".join(exprs) + f"\nFROM {source};", 1)
        row = res.rows[0]
        total = int(row[0] or 0)
        sampled = total >= sample and (rows is None or rows > sample)
        out: dict[str, dict[str, Any]] = {}
        for i, c in enumerate(cols):
            nonnull, distinct, lo, hi = row[1 + 4 * i: 5 + 4 * i]
            p: dict[str, Any] = {"kind": c["kind"], "rows": total, "empty": total - int(nonnull or 0),
                                 "sampled": sampled, "table_rows": rows}
            if distinct is not None:
                p["distinct"] = int(distinct)
            if lo is not None:
                p["min"], p["max"] = lo, hi
                if c["kind"] == "text":
                    p["as_date"] = True
            if c["kind"] in ("text", "bit") and p.get("distinct") and p["distinct"] <= cs.max_distinct_for_values:
                try:
                    vals = self.run(
                        "SET NOCOUNT ON;\n"
                        f"SELECT TOP ({cs.max_values}) p.{q(c['name'])}, COUNT_BIG(1)\n"
                        f"FROM (SELECT TOP ({sample}) {q(c['name'])} FROM {self.three_part(table)}) AS p\n"
                        f"WHERE p.{q(c['name'])} IS NOT NULL\n"
                        f"GROUP BY p.{q(c['name'])}\n"
                        "ORDER BY COUNT_BIG(1) DESC;", cs.max_values)
                    p["values"] = [[str(v), int(n)] for v, n in vals.rows if v is not None]
                except Exception as exc:  # noqa: BLE001 - one column must not lose the table's profile
                    log.warn(f"cache: values of {table}.{c['name']} skipped ({exc})")
            out[c["name"].lower()] = p
        return out

    def value_hints(self, table: str, cols: list[dict[str, Any]], limit: int) -> str:
        hint_cols = [c["name"] for c in cols if c["name"].lower().endswith(_HINT_SUFFIXES)
                     and c["kind"] in ("text", "number", "bit")]
        if not hint_cols:
            return ""
        names = ", ".join(q(c) for c in hint_cols)
        res = self.run(f"SET NOCOUNT ON;\nSELECT DISTINCT TOP ({limit}) {names}\nFROM {self.three_part(table)}\n"
                       f"ORDER BY {names};", limit)
        if not res.rows:
            return ""
        vals = ["|".join("" if v is None else str(v).strip() for v in r) for r in res.rows]
        return f"- {table} ({', '.join(hint_cols)}): " + "; ".join(vals)

    # ── the whole build ──────────────────────────────────────────────────────────────────────────────────────────

    def cluster_ranking(self, cluster: Any, tables: list[str], limit: int = 50) -> list[list[Any]]:
        """The cluster names with the number of records that use each, most first (area keys cluster_names,
        cluster_key, cluster_used_in). Empty when the link is not set, names a table outside the area or a hidden
        column."""
        names = str(getattr(cluster, "cluster_names", "") or "").lower()
        key = str(getattr(cluster, "cluster_key", "") or "").lower()
        used = str(getattr(cluster, "cluster_used_in", "") or "").lower()
        if names.count(".") != 2 or used.count(".") != 2 or not key:
            return []
        ls, lt, lname = names.split(".")
        us, ut, ucol = used.split(".")
        if f"{ls}.{lt}" not in tables or f"{us}.{ut}" not in tables:
            log.warn(f"cache: cluster ranking skipped ({names} or {used} is not one of the area's tables)")
            return []
        if any(self.hidden(s, t, c) for s, t, c in ((ls, lt, lname), (ls, lt, key), (us, ut, ucol))):
            return []
        lookup, records = self.three_part(f"{ls}.{lt}"), self.three_part(f"{us}.{ut}")
        res = self.run(f"SET NOCOUNT ON;\nSELECT TOP ({int(limit)}) c.{q(lname)} AS name, COUNT_BIG(1) AS records\n"
                       f"FROM {lookup} AS c\n"
                       f"JOIN {records} AS u ON u.{q(ucol)} = c.{q(key)}\n"
                       f"WHERE c.{q(lname)} IS NOT NULL\nGROUP BY c.{q(lname)}\n"
                       f"ORDER BY COUNT_BIG(1) DESC, c.{q(lname)};", limit)
        return [[str(r[0]), int(r[1] or 0)] for r in res.rows if r and r[0] is not None]

    def build(self, tables: list[str], functions: list[str], date_columns: list[str], folder: Path,
              cluster: Any = None) -> dict:
        started = time.time()
        tables = [t.lower() for t in tables]
        log.info(f"cache: reading the catalog for {len(tables)} tables")
        cols = self.columns(tables)
        pks = self.primary_keys(tables)
        fks = self.foreign_keys(tables)
        objects = self.objects(tables)
        missing = [t for t in tables if t not in cols]
        for t in missing:
            log.warn(f"cache: {t} was not found or has no visible column (check the login's permissions)")
        for t, cl in cols.items():
            for c in cl:
                c["pk"] = c["name"].lower() in pks.get(t, set())
        sigs = []
        for f in functions:
            try:
                sigs.append(self.function_signature(f))
            except Exception as exc:  # noqa: BLE001
                log.warn(f"cache: signature of {f} not read ({exc})")
        structure = {"tables": {t: {"object": objects.get(t, ("TABLE", None))[0], "columns": cols[t],
                                    "fks": fks.get(t, [])} for t in tables if t in cols},
                     "functions": sigs}
        date_set = {d.lower() for d in date_columns}
        profiles: dict[str, Any] = {}
        hints: list[str] = []
        cs = self.cfg.settings.cache
        for t in tables:
            if t not in cols:
                continue
            rows = objects.get(t, ("TABLE", None))[1]
            log.info(f"cache: profiling {t} ({'view' if rows is None else f'{rows:,} rows'}, {len(cols[t])} columns)")
            try:
                profiles[t] = self.profile(t, cols[t], rows, date_set)
            except Exception as exc:  # noqa: BLE001 - the schema is still useful without the profile
                log.warn(f"cache: profile of {t} failed ({exc})")
            if rows is not None and rows <= cs.small_table_rows:
                try:
                    h = self.value_hints(t, cols[t], cs.max_values)
                    if h:
                        hints.append(h)
                except Exception as exc:  # noqa: BLE001
                    log.warn(f"cache: value hints of {t} failed ({exc})")
        ranked: list[list[Any]] = []
        if cluster is not None:
            try:
                ranked = self.cluster_ranking(cluster, tables)
            except Exception as exc:  # noqa: BLE001 - the one-cluster run falls back to the cached names
                log.warn(f"cache: cluster ranking failed ({exc})")
        folder.mkdir(parents=True, exist_ok=True)
        store.write_text(folder / store.SCHEMA, render_schema(structure))
        store.write_json(folder / store.PROFILES, {"built_at": time.time(), "sample_rows": cs.sample_rows,
                                                   "tables": profiles})
        hint_text = ("VALUE HINTS (real coded values from the lookup tables — filter, join and decode using these "
                     "ACTUAL values rather than guessing them):\n" + "\n".join(hints)) if hints else ""
        store.write_text(folder / store.HINTS, hint_text)
        store.write_text(folder / store.FUNCTIONS, render_functions(sigs))
        store.write_json(folder / store.STRUCTURE, structure)
        store.write_text(folder / store.FINGERPRINT, store.fingerprint(structure))
        meta = {"built_at": time.time(), "database": self.database, "tables": tables, "missing": missing,
                "functions": functions, "version": store.BUILDER_VERSION, "cluster_ranked": ranked,
                "seconds": round(time.time() - started, 1)}
        store.write_json(folder / store.META, meta)
        log.info(f"cache: written to {folder} in {meta['seconds']} s")
        return meta


def render_schema(structure: dict[str, Any]) -> str:
    lines: list[str] = []
    for table, t in structure["tables"].items():
        lines.append(f"TABLE {table}" + ("  (view)" if t.get("object") == "VIEW" else ""))
        for c in t["columns"]:
            name = c["name"] if c["name"].replace("_", "").isalnum() else q(c["name"])
            lines.append(f"  - {name} {c['type']}{'' if c['nullable'] else ' NOT NULL'}{' PK' if c['pk'] else ''}")
        for fk in t.get("fks", []):
            lines.append(f"  FK: {fk}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def render_functions(sigs: list[dict[str, Any]]) -> str:
    out = []
    for s in sigs:
        params = ", ".join(f"{n} {t}" for n, t in s["parameters"])
        cols = ", ".join(f"{n} {t}" for n, t in s["columns"])
        out.append(f"{s['name']}({params}) -> {cols}")
    return "\n".join(out) + ("\n" if out else "")
