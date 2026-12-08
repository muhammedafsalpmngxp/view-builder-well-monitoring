"""One check result. Kept as plain dicts in the graph state, so they serialize as they are."""
from __future__ import annotations

from typing import Any, Iterable

PASS, WARN, FAIL, SKIP = "PASS", "WARN", "FAIL", "SKIP"


def check(id_: str, query: str, status: str, title: str, detail: str = "", run: str = "") -> dict[str, Any]:
    return {"id": id_, "query": query, "status": status, "title": title, "detail": detail, "run": run}


def fails(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in items if c.get("status") == FAIL]


def warns(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in items if c.get("status") == WARN]


def line(c: dict[str, Any]) -> str:
    where = c.get("query", "") + (f" @{c['run']}" if c.get("run") else "")
    return f"[{c['id']}] {where}: {c.get('title', '')}" + (f": {c['detail']}" if c.get("detail") else "")


def counts(items: Iterable[dict[str, Any]]) -> dict[str, int]:
    out = {PASS: 0, WARN: 0, FAIL: 0, SKIP: 0}
    for c in items:
        out[c.get("status", SKIP)] = out.get(c.get("status", SKIP), 0) + 1
    return out
