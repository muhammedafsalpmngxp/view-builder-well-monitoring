"""The subjects (areas) and their rules files: domain/index.yaml, picking the area of a request, the rules text the
agents read, and `rules sync` (the project's copy of a rules file made from its master with listed changes)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from app.config import get_config


class SectionChange(BaseModel):
    heading: str
    text: str = ""


class TextChange(BaseModel):
    find: str
    replace: str


class SyncEntry(BaseModel):
    master: str
    copy_: str = Field("", alias="copy")
    replace_sections: list[SectionChange] = []
    replace_text: list[TextChange] = []


class WindowNames(BaseModel):
    """The variables that hold a window's first and last date, without the @."""
    start: str = ""
    end: str = ""


class Area(BaseModel):
    name: str = ""
    title: str = ""
    description: str = ""               # one line on what the subject covers: the router's model reads it
    keywords: list[str] = []
    files: list[str] = []
    sync: list[SyncEntry] = []
    tables: list[str] = []
    table_functions: list[str] = []
    sc: bool = False
    as_of: str = ""
    parameters: dict[str, dict[str, str]] = {}
    values: list[str] = []
    text_ids: list[str] = []
    date_columns: list[str] = []
    filter_markers: list[str] = []
    cluster_names: str = ""
    # optional: the lookup's key column and the 'schema.table.column' of a records table that holds it; the cache
    # then ranks the clusters by the records that use them and the one-cluster test run takes the first
    cluster_key: str = ""
    cluster_used_in: str = ""
    # optional: the defaults the rules give dashboard parameters (S02 holds the queries to them, whitespace and case
    # ignored), and the variables a window the request fixes is built in (S15). Empty = not checked.
    parameter_defaults: dict[str, str] = {}
    window: WindowNames = WindowNames()

    @property
    def table_set(self) -> set[str]:
        return {t.lower() for t in self.tables}

    def params_for(self, kind: str, sc: bool = False) -> dict[str, str]:
        out = dict(self.parameters.get("common", {}))
        if kind == "trend":
            out.update(self.parameters.get("trend", {}))
        if sc:
            out.update(self.parameters.get("sc", {}))
        return out

    def outputs_allowed(self) -> list[str]:
        return ["chart", "drilldown"] + (["sc_drilldown"] if self.sc else [])


class Index(BaseModel):
    database: str
    areas: dict[str, Area]


class NoRules(ValueError):
    """No rules file covers the request."""


def rules_dir() -> Path:
    return get_config().path("domain")


@lru_cache(maxsize=1)
def index() -> Index:
    data = yaml.safe_load((rules_dir() / "index.yaml").read_text(encoding="utf-8"))
    idx = Index.model_validate(data)
    for name, area in idx.areas.items():
        area.name = name
    return idx


def area(name: str) -> Area:
    idx = index()
    if name not in idx.areas:
        raise NoRules(f"No rules for '{name}'. Subjects with rules: {', '.join(sorted(idx.areas))}.")
    return idx.areas[name]


_WORD = re.compile(r"[A-Za-z0-9_']+")


def keyword_winners(request: str) -> list[str]:
    """The areas whose keywords the request uses most (whole words, any case): one name, several on a tie, or none."""
    words = [w.lower().strip("'") for w in _WORD.findall(request or "")]
    scores: dict[str, int] = {}
    for name, a in index().areas.items():
        keys = {k.lower() for k in a.keywords}
        scores[name] = sum(1 for w in words if w in keys)
    best = max(scores.values(), default=0)
    return [n for n, s in scores.items() if s == best and s > 0]


def subjects_text(names: list[str] | None = None) -> str:
    """One line per area (name, title, description): what the router's model chooses from."""
    areas = index().areas
    return "\n".join(f"- {n}: {areas[n].title}" + (f". {areas[n].description}" if areas[n].description else "")
                     for n in (names or sorted(areas)))


def pick_area(request: str, hint: str = "") -> Area:
    """The area named by ``hint``, else the one area whose keywords the request uses most. No match or a tie
    raises NoRules: the tool never writes SQL without rules."""
    if hint:
        return area(hint.strip().lower())
    winners = keyword_winners(request)
    if len(winners) != 1:
        names = ", ".join(f"{n} ({index().areas[n].title})" for n in sorted(index().areas))
        why = "names no subject" if not winners else "matches several subjects: " + ", ".join(winners)
        raise NoRules(f"The request {why}. Subjects with rules: {names}. Name one with --area.")
    return index().areas[winners[0]]


def rules_text(a: Area) -> str:
    """The area's rules files, joined, each headed by its file name."""
    parts = []
    for f in a.files:
        path = rules_dir() / f
        if not path.exists():
            raise NoRules(f"The rules file {path} is missing: run `python main.py rules sync`.")
        parts.append(f"<!-- rules file: {f} -->\n" + path.read_text(encoding="utf-8").strip())
    return "\n\n".join(parts)


# ── rules sync ───────────────────────────────────────────────────────────────────────────────────────────────────

def _level(line: str) -> int:
    m = re.match(r"^(#{1,6})\s", line)
    return len(m.group(1)) if m else 0


def apply_changes(master: str, entry: SyncEntry) -> tuple[str, list[str]]:
    """The master text with the entry's sections and texts replaced, and what could not be found."""
    lines = master.splitlines()
    missing: list[str] = []
    for change in entry.replace_sections:
        start = next((i for i, l in enumerate(lines) if l.strip() == change.heading.strip()), None)
        if start is None:
            missing.append(f"section '{change.heading}'")
            continue
        level = _level(lines[start])
        end = next((i for i in range(start + 1, len(lines)) if 0 < _level(lines[i]) <= level), len(lines))
        new = change.text.rstrip("\n").splitlines() + ([""] if change.text.strip() else [])
        lines[start:end] = new
    text = "\n".join(lines) + "\n"
    for change in entry.replace_text:
        if change.find not in text:
            missing.append(f"text '{change.find}'")
            continue
        text = text.replace(change.find, change.replace)
    return text, missing


@dataclass
class SyncResult:
    copy: Path
    changed: bool
    missing: list[str]
    master_found: bool


def sync(area_name: str | None = None, check: bool = False) -> list[SyncResult]:
    """Writes each copy from its master (or, with check, only reports whether it is up to date)."""
    results = []
    for name, a in index().areas.items():
        if area_name and name != area_name:
            continue
        for entry in a.sync:
            master = Path(entry.master)
            copy = rules_dir() / entry.copy_
            if not master.exists():
                results.append(SyncResult(copy, False, [f"master {master} not found"], False))
                continue
            text, missing = apply_changes(master.read_text(encoding="utf-8"), entry)
            current = copy.read_text(encoding="utf-8") if copy.exists() else None
            changed = current != text
            if changed and not check:
                copy.parent.mkdir(parents=True, exist_ok=True)
                tmp = copy.with_suffix(copy.suffix + ".tmp")
                tmp.write_text(text, encoding="utf-8")
                tmp.replace(copy)
            results.append(SyncResult(copy, changed, missing, True))
    return results
