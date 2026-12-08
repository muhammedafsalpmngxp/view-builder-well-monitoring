"""The cache folder (design 11.2): its key, its age, its structure fingerprint and atomic writes."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

from sqlviewbuilder.config import Config

BUILDER_VERSION = "1"

SCHEMA = "schema.txt"
PROFILES = "profiles.json"
HINTS = "value_hints.txt"
FUNCTIONS = "functions.txt"
FINGERPRINT = "schema.fingerprint"
META = "meta.json"
STRUCTURE = "structure.json"


def cache_key(cfg: Config, tables: list[str]) -> str:
    """``<db>-<sha256[:16]>`` over the server, port, database, tables, hidden columns, secret markers and the
    builder version: a change to any of them gives a new folder."""
    db = cfg.env.db
    payload = {
        "server": db.server.lower(), "port": db.port, "database": db.name.lower(),
        "tables": sorted(t.lower() for t in tables),
        "hidden": sorted(h.lower() for h in cfg.allowlist.hidden_columns),
        "markers": sorted(m.lower() for m in cfg.allowlist.secret_markers),
        "version": BUILDER_VERSION,
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    return f"{db.name}-{digest}"


def cache_dir(cfg: Config, tables: list[str]) -> Path:
    return cfg.path(cfg.settings.cache.dir) / cache_key(cfg, tables)


def fingerprint(structure: dict[str, Any]) -> str:
    """SHA-256 of the structure (columns, types, keys, function signatures); row counts are not part of it."""
    return hashlib.sha256(json.dumps(structure, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write_json(path: Path, data: Any) -> None:
    write_text(path, json.dumps(data, indent=1, ensure_ascii=False, default=str))


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def age_hours(folder: Path) -> float | None:
    meta = read_json(folder / META)
    if not meta or "built_at" not in meta:
        return None
    return (time.time() - float(meta["built_at"])) / 3600.0


def is_complete(folder: Path) -> bool:
    return all((folder / f).exists() for f in (SCHEMA, PROFILES, FINGERPRINT, META, STRUCTURE))


def is_fresh(folder: Path, max_age_hours: float) -> bool:
    age = age_hours(folder)
    return is_complete(folder) and age is not None and age <= max_age_hours
