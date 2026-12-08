"""trace.jsonl (design 6): one line per node run and per route, collected from the log events. Summaries only: no
prompts, no rows, no credentials."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class Trace:
    """A log sink: ``with log.sink(trace): ...`` then ``trace.write(folder)``."""

    def __init__(self) -> None:
        self.lines: list[dict[str, Any]] = []

    def __call__(self, event: dict[str, Any]) -> None:
        kind = event.get("kind")
        if kind == "node_end":
            self.lines.append({"t": event["t"], "node": event["node"], "ms": event["ms"],
                               "status": event.get("status", ""), "summary": event.get("summary", "")})
        elif kind == "route":
            self.lines.append({"t": event["t"], "route": f"{event['src']} -> {event['dst']}", "why": event["why"]})
        elif kind == "llm_response":
            self.lines.append({"t": event["t"], "llm": event["agent"], "call": event["call"], "ms": event["ms"],
                               "usage": event.get("usage", {}), "error": event.get("error", "")})

    def write(self, folder: str | Path) -> Path:
        path = Path(folder) / "trace.jsonl"
        path.write_text("".join(json.dumps(x, ensure_ascii=False, default=str) + "\n" for x in self.lines),
                        encoding="utf-8")
        return path
