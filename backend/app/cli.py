"""Command line. Run from backend/ (``python -m app ...`` works the same).

    python main.py build "<request>" [--area flaf] [--outputs chart,drilldown] [--no-run]
    python main.py cache build [--area flaf]
    python main.py cache show <schema.table> [--area flaf]
    python main.py validate <file.sql> [--area flaf]
    python main.py rules sync [--check]
    python main.py ui                 (or: python serve.py)
    python main.py doctor
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app import rules
from app import observability as log
from app.graph import prompts
from app.config import get_config


def _build(a: argparse.Namespace) -> int:
    from app.runner import build

    outputs = [o.strip() for o in a.outputs.split(",") if o.strip()] if a.outputs else None
    res = build(a.request, area=a.area or "", outputs=outputs, no_run=a.no_run)
    print()
    print(("VERIFIED" if res.verified else "NOT VERIFIED") + f" · stop: {res.stop_reason} · files: {res.out_dir}")
    if res.error:
        print(res.error)
    return 0 if res.verified else 1


def _area(name: str) -> rules.Area:
    return rules.area(name or next(iter(rules.index().areas)))


def _cache(a: argparse.Namespace) -> int:
    from app.cache import context

    cfg = get_config()
    area = _area(a.area)
    if a.action == "build":
        data = context.ensure(cfg, area, force=True)
        print(f"cache: {data.folder} · {len(data.tables)} tables")
        return 0 if not data.empty else 1
    data = context.ensure(cfg, area)
    one = rules.Area(**{**area.model_dump(), "tables": [a.table]})
    print(context.schema_block(data, one, cfg))
    return 0


def _validate(a: argparse.Namespace) -> int:
    from app import safety

    cfg = get_config()
    area = _area(a.area)
    sql = Path(a.file).read_text(encoding="utf-8-sig")
    gate, tree = safety.validate(sql, cfg.allowlist, cfg.settings.limits, set(area.tables))
    for label, problems in (("statement shapes", gate), ("syntax tree", tree)):
        print(f"{label}: " + ("PASS" if not problems else "FAIL"))
        for p in problems:
            print(f"  - {p}")
    return 0 if not gate and not tree else 1


def _rules(a: argparse.Namespace) -> int:
    bad = 0
    for r in rules.sync(check=a.check):
        state = "master not found" if not r.master_found else ("changed" if r.changed else "up to date")
        if r.missing:
            state += " · sections not found: " + ", ".join(r.missing)
        bad += int(not r.master_found or bool(r.missing) or (a.check and r.changed))
        print(f"{r.copy}: {state}")
    return 1 if bad else 0


def _ui(_a: argparse.Namespace) -> int:
    from app.api.main import serve

    serve()
    return 0


def _doctor(_a: argparse.Namespace) -> int:
    """Readiness only: says which settings are set, never their values."""
    cfg = get_config()
    ok = True

    def say(good: bool, text: str) -> None:
        nonlocal ok
        ok &= good
        print(("  ok   " if good else "  FAIL ") + text)

    print(f"home: {cfg.home}")
    say((cfg.home / ".env").exists(), ".env file present")
    try:
        prompts.check()
        say(True, "prompt files match the code")
    except Exception as exc:  # noqa: BLE001
        say(False, f"prompt files: {exc}")
    for name, area in rules.index().areas.items():
        try:
            rules.rules_text(area)
            say(True, f"rules for {name} present")
        except rules.NoRules as exc:
            say(False, str(exc))
    say(cfg.env.llm.ready, "LLM settings set (SVB_LLM_API_KEY, SVB_LLM_MODEL)")
    say(cfg.env.db.ready, "database settings set (SVB_DB_SERVER, SVB_DB_USER, SVB_DB_PASSWORD)")
    if cfg.env.db.ready:
        from app.db.connection import run_query

        try:
            res = run_query("SET NOCOUNT ON;\nSELECT 1 AS [ok];", max_rows=1, cfg=cfg)
            say(not res.error and res.rows == [[1]], "database answers SELECT 1" + (f": {res.error}" if res.error else ""))
        except Exception as exc:  # noqa: BLE001
            say(False, f"database: {type(exc).__name__}: {exc}")
    print("ready" if ok else "not ready: fix the FAIL lines")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="sqlviewbuilder", description="Chart SQL from a request, checked and run.")
    sub = p.add_subparsers(dest="command", required=True)

    b = sub.add_parser("build", help="turn a chart request into checked SQL")
    b.add_argument("request")
    b.add_argument("--area", default="")
    b.add_argument("--outputs", default="", help="e.g. chart,drilldown,sc_drilldown")
    b.add_argument("--no-run", action="store_true", help="stop after the static checks: no database")
    b.set_defaults(fn=_build)

    c = sub.add_parser("cache", help="the table structure and values cache")
    cs = c.add_subparsers(dest="action", required=True)
    cb = cs.add_parser("build")
    cb.add_argument("--area", default="")
    show = cs.add_parser("show")
    show.add_argument("table", help="schema.table")
    show.add_argument("--area", default="")
    c.set_defaults(fn=_cache)

    v = sub.add_parser("validate", help="run the safety checks on a .sql file")
    v.add_argument("file")
    v.add_argument("--area", default="")
    v.set_defaults(fn=_validate)

    r = sub.add_parser("rules", help="the rules files")
    rs = r.add_subparsers(dest="action", required=True)
    sync = rs.add_parser("sync")
    sync.add_argument("--check", action="store_true", help="only report")
    r.set_defaults(fn=_rules)

    sub.add_parser("ui", help="the web page").set_defaults(fn=_ui)
    sub.add_parser("doctor", help="check the settings and the database").set_defaults(fn=_doctor)

    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except (rules.NoRules, FileNotFoundError) as exc:
        log.error(str(exc))
        return 2


if __name__ == "__main__":
    sys.exit(main())
