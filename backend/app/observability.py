"""What the run is doing, on the console with rich (design: every node, route, LLM call, SQL, check and result
preview), and as events for the web page and trace.jsonl.

Never logged: the .env values. Prompts are shown in full only with logging.prompts = full (SVB_LOG_PROMPTS=full);
the default shows their size and first lines.

Every event also goes to a rotating log file (settings logging.file), one line each:
``<time> run=<run id> <kind> <JSON of the event's fields>``, cut to logging.file_line_chars.
"""
from __future__ import annotations

import contextlib
import json
import logging
import threading
import time
from contextvars import ContextVar
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable, Iterator

from rich import box
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

console = Console(highlight=False, soft_wrap=False)

Sink = Callable[[dict[str, Any]], None]
_sinks: ContextVar[tuple[Sink, ...]] = ContextVar("svb_log_sinks", default=())
_prompts: ContextVar[str] = ContextVar("svb_log_prompts", default="summary")
_rows: ContextVar[int] = ContextVar("svb_log_rows", default=8)
_run: ContextVar[str] = ContextVar("svb_log_run", default="-")

_file_logger = logging.getLogger("sqlviewbuilder.events")
_file_logger.propagate = False
_file_logger.setLevel(logging.INFO)
_file_lock = threading.Lock()
_file_state: dict[str, Any] = {"path": None, "line_chars": 4000}

_STATUS_STYLE = {"PASS": "green", "WARN": "yellow", "FAIL": "bold red", "SKIP": "dim"}
EVENT_TEXT_LIMIT = 20000


@contextlib.contextmanager
def sink(fn: Sink) -> Iterator[None]:
    """Sends every event of this context (thread) to ``fn`` too."""
    token = _sinks.set(_sinks.get() + (fn,))
    try:
        yield
    finally:
        _sinks.reset(token)


def configure(prompts: str = "summary", rows: int = 8) -> None:
    _prompts.set((prompts or "summary").lower())
    _rows.set(int(rows))


@contextlib.contextmanager
def run_context(run_id: str) -> Iterator[None]:
    """Tags every log-file line of this context (thread) with the run id."""
    token = _run.set(run_id or "-")
    try:
        yield
    finally:
        _run.reset(token)


def configure_file(path: Path | str | None, max_bytes: int = 5_000_000, backups: int = 5,
                   line_chars: int = 4000) -> None:
    """Sends every event to a rotating file from now on; ``None`` (or blank) stops. Calling it again with the same
    path keeps the open file, so each run can call it."""
    target = Path(path).resolve() if path else None
    with _file_lock:
        _file_state["line_chars"] = int(line_chars)
        if target == _file_state["path"]:
            return
        for handler in list(_file_logger.handlers):
            _file_logger.removeHandler(handler)
            handler.close()
        _file_state["path"] = target
        if target is None:
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(target, maxBytes=int(max_bytes), backupCount=int(backups), encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
        _file_logger.addHandler(handler)


def _to_file(kind: str, data: dict[str, Any]) -> None:
    if _file_state["path"] is None:
        return
    limit = _file_state["line_chars"]
    line = f"run={_run.get()} {kind} " + json.dumps(data, ensure_ascii=False, default=str)
    if len(line) > limit:
        line = line[:limit] + "…"
    try:
        _file_logger.info(line)
    except Exception:  # noqa: BLE001 - a full disk must not stop the run
        pass


def emit(kind: str, **data: Any) -> None:
    event = {"t": round(time.time(), 3), "kind": kind, **data}
    _to_file(kind, data)
    for fn in _sinks.get():
        try:
            fn(event)
        except Exception:  # noqa: BLE001 - a broken listener must not stop the run
            pass


def _cut(text: str, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit] + f"\n… ({len(text) - limit:,} more characters)"


# ── nodes and routes ─────────────────────────────────────────────────────────────────────────────────────────────

def node_start(node: str, detail: str = "") -> None:
    console.rule(f"[bold cyan]{escape(node)}[/]" + (f"  [dim]{escape(detail)}[/]" if detail else ""), style="cyan")
    emit("node_start", node=node, detail=detail)


def node_end(node: str, ms: int, summary: str, status: str = "ok") -> None:
    style = {"ok": "green", "fail": "bold red", "warn": "yellow", "stop": "magenta"}.get(status, "white")
    console.print(f"[{style}]● {escape(node)}[/] [dim]{ms:,} ms[/]  {escape(summary)}")
    emit("node_end", node=node, ms=ms, summary=summary, status=status)


def route(src: str, dst: str, why: str) -> None:
    console.print(f"[bold magenta]→ route[/] {escape(src)} [magenta]→[/] [bold]{escape(dst)}[/]  [dim]{escape(why)}[/]")
    emit("route", src=src, dst=dst, why=why)


# ── LLM calls ────────────────────────────────────────────────────────────────────────────────────────────────────

def llm_request(agent: str, model: str, params: dict[str, Any], system: str, user: str, call_no: int) -> None:
    full = _prompts.get() == "full"
    head = (f"[bold]{escape(agent)}[/] call #{call_no} · model [cyan]{escape(model)}[/] · "
            f"params {escape(json.dumps(params))}\n"
            f"system prompt {len(system):,} chars · user message {len(user):,} chars")
    body = user if full else _cut(user, 1500)
    renderables = Text.from_markup(head + "\n\n") + Text(body)
    if full:
        renderables += Text("\n\n──── system prompt ────\n" + system, style="dim")
    console.print(Panel(renderables, title=f"LLM request → {agent}", border_style="blue", box=box.ROUNDED))
    emit("llm_request", agent=agent, model=model, params=params, call=call_no, system_chars=len(system),
         user_chars=len(user), user=_cut(user, EVENT_TEXT_LIMIT))


def llm_response(agent: str, model: str, text: str, usage: dict[str, Any], ms: int, call_no: int,
                 error: str = "") -> None:
    full = _prompts.get() == "full"
    if error:
        console.print(Panel(Text(error, style="red"), title=f"LLM error ← {agent}", border_style="red"))
    else:
        head = f"{ms:,} ms · tokens in {usage.get('input_tokens', '?')} / out {usage.get('output_tokens', '?')}"
        if usage.get("reasoning_tokens"):
            head += f" (reasoning {usage['reasoning_tokens']})"
        body = text if full else _cut(text, 3000)
        console.print(Panel(Text(head + "\n\n", style="dim") + Text(body), title=f"LLM reply ← {agent}",
                            border_style="green", box=box.ROUNDED))
    emit("llm_response", agent=agent, model=model, ms=ms, usage=usage, call=call_no, error=error,
         text=_cut(text, EVENT_TEXT_LIMIT))


# ── SQL, checks and rows ─────────────────────────────────────────────────────────────────────────────────────────

def sql(title: str, text: str) -> None:
    console.print(Panel(Syntax(text or "", "sql", theme="monokai", word_wrap=True, line_numbers=False),
                        title=title, border_style="cyan"))
    emit("sql", title=title, sql=_cut(text, EVENT_TEXT_LIMIT))


def checks(title: str, items: list[dict[str, Any]]) -> None:
    table = Table(title=title, box=box.SIMPLE_HEAVY, show_lines=False, expand=False)
    for col in ("id", "query", "run", "status", "check", "detail"):
        table.add_column(col, overflow="fold", max_width=90 if col == "detail" else None)
    for c in items:
        status = c.get("status", "")
        table.add_row(c.get("id", ""), c.get("query", ""), c.get("run", ""),
                      f"[{_STATUS_STYLE.get(status, 'white')}]{status}[/]", escape(c.get("title", "")),
                      escape(c.get("detail", "")))
    console.print(table)
    emit("checks", title=title, checks=items)


def rows(title: str, columns: list[str], data: list[list[Any]], total: int, ms: int = 0, error: str = "") -> None:
    if error:
        console.print(Panel(Text(error, style="red"), title=f"{title}: error", border_style="red"))
        emit("rows", title=title, columns=[], rows=[], total=0, ms=ms, error=error)
        return
    limit = _rows.get()
    table = Table(title=f"{title} · {total:,} rows · {ms:,} ms", box=box.MINIMAL_HEAVY_HEAD)
    for c in columns:
        table.add_column(escape(str(c)), overflow="fold", max_width=40)
    for r in data[:limit]:
        table.add_row(*[escape("" if v is None else str(v)) for v in r])
    if total > limit:
        table.caption = f"first {limit} of {total:,}"
    console.print(table)
    emit("rows", title=title, columns=columns, rows=data[:50], total=total, ms=ms, error="")


def info(message: str) -> None:
    console.print(f"[dim]·[/] {escape(message)}")
    emit("info", message=message)


def warn(message: str) -> None:
    console.print(f"[yellow]![/] {escape(message)}")
    emit("warn", message=message)


def error(message: str) -> None:
    console.print(f"[bold red]✖[/] {escape(message)}")
    emit("error", message=message)


def panel(title: str, body: str, style: str = "white") -> None:
    console.print(Panel(Text(body), title=title, border_style=style))
    emit("panel", title=title, body=_cut(body, EVENT_TEXT_LIMIT))
