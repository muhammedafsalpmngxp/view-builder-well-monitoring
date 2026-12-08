"""The LLM client (design 9.5): a small version of Ask Data's.

- ``ChatOpenAI`` on the OpenAI-compatible endpoint in ``.env`` (base URL, model, key). Azure gets the key as an
  ``api-key`` header; every other provider as a Bearer token.
- One model (SVB_LLM_MODEL) for every agent. Each agent's settings come from ``settings.yaml: llm`` (temperature,
  reasoning effort, JSON mode, output limit).
- A model that rejects one of those optional parameters is asked again without it; the rejection is remembered per
  model for the rest of the process.
- Usage is added up per agent. Every full prompt and reply is saved under ``<out_dir>/llm/``; the console shows them
  through ``log`` (in full only with logging.prompts = full). The key is never logged or saved.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from app import observability as log
from app.config import Config

#: Optional parameters, and the words a provider's error uses when it rejects one.
_OPTIONAL = (
    ("temperature", ("temperature",)),
    ("reasoning_effort", ("reasoning", "effort")),
    ("response_format", ("response_format", "json_object", "json mode")),
    ("max_tokens", ("max_tokens", "max_completion_tokens", "max_output_tokens")),
)
#: (model, parameter) pairs a model has rejected in this process.
_REJECTED: set[tuple[str, str]] = set()


class LlmError(RuntimeError):
    """The model could not answer."""


class LlmUnavailable(LlmError):
    """The model settings are missing."""


@dataclass
class Reply:
    text: str
    model: str
    ms: int
    usage: dict[str, int] = field(default_factory=dict)


def _sent(value: Any) -> bool:
    """Whether an optional parameter goes in the request. Not ``value in (None, "", False)``: 0 == False, so a rejected
    temperature of 0 would never be dropped."""
    return value is not None and value is not False and value != ""


def _text(content: Any) -> str:
    if isinstance(content, list):                       # some providers send content parts
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return content if isinstance(content, str) else str(content or "")


def _usage(reply: Any) -> dict[str, int]:
    meta = getattr(reply, "usage_metadata", None) or {}
    details = meta.get("output_token_details") or {}
    return {"input_tokens": int(meta.get("input_tokens") or 0), "output_tokens": int(meta.get("output_tokens") or 0),
            "reasoning_tokens": int(details.get("reasoning") or 0)}


class Llm:
    def __init__(self, cfg: Config, out_dir: Path | None = None, factory: Callable[..., Any] | None = None):
        env = cfg.env.llm
        if not env.ready:
            raise LlmUnavailable("The model settings are missing: set SVB_LLM_API_KEY and SVB_LLM_MODEL in .env.")
        if factory is None:
            from langchain_openai import ChatOpenAI
            factory = ChatOpenAI
        self.cfg, self.env, self.settings = cfg, env, cfg.settings.llm
        self.out_dir = out_dir
        self.factory = factory
        self.usage: dict[str, dict[str, int]] = {}
        self.calls = 0

    def _params(self, agent: str, model: str) -> dict[str, Any]:
        a = self.settings.agents.get(agent)
        params = {"temperature": self.settings.temperature,
                  "reasoning_effort": (a.reasoning_effort if a else "") or "",
                  "response_format": bool(a.json_) if a else False,
                  "max_tokens": self.settings.max_output_tokens or None}
        for name, _words in _OPTIONAL:
            if (model, name) in _REJECTED:
                params[name] = None
        return params

    def _build(self, params: dict[str, Any], model: str) -> Any:
        kwargs: dict[str, Any] = {
            "model": model, "base_url": self.env.base_url.rstrip("/"), "api_key": self.env.api_key,
            "default_headers": {"api-key": self.env.api_key} if self.env.provider == "azure" else None,
            "timeout": self.settings.timeout_seconds, "max_retries": self.settings.retries,
        }
        if _sent(params["temperature"]):
            kwargs["temperature"] = params["temperature"]
        if _sent(params["reasoning_effort"]):
            kwargs["reasoning_effort"] = params["reasoning_effort"]
        if _sent(params["max_tokens"]):
            kwargs["max_tokens"] = params["max_tokens"]
        if _sent(params["response_format"]):
            kwargs["model_kwargs"] = {"response_format": {"type": "json_object"}}
        return self.factory(**kwargs)

    def _clean(self, text: str) -> str:
        return text.replace(self.env.api_key, "***") if self.env.api_key else text

    def chat(self, agent: str, system: str, user: str,
             history: list[tuple[str, str]] | None = None) -> Reply:
        """One call. ``history`` (role, text) pairs follow the first user message: a reformat request carries the
        model's own bad reply and the parser's complaint."""
        self.calls += 1
        call_no = self.calls
        model = self.env.model
        params = self._params(agent, model)
        shown = {k: v for k, v in params.items() if _sent(v)}
        sent_user = user + "".join(f"\n\n[{role}]\n{text}" for role, text in history or [])
        log.llm_request(agent, model, shown, system, sent_user, call_no)
        started = time.perf_counter()
        while True:
            try:
                reply = self._build(params, model).invoke([("system", system), ("user", user), *(history or [])])
                break
            except Exception as exc:  # noqa: BLE001 - every provider error is judged here
                message = str(exc).lower()
                rejected = next((name for name, words in _OPTIONAL
                                 if _sent(params[name]) and any(w in message for w in words)), None)
                if rejected is None:
                    ms = int((time.perf_counter() - started) * 1000)
                    error = self._clean(f"{type(exc).__name__}: {exc}")
                    log.llm_response(agent, model, "", {}, ms, call_no, error=error)
                    self._save(call_no, agent, model, shown, system, sent_user, "", {}, ms, error)
                    raise LlmError(f"The model call failed ({agent}): {error[:600]}") from None
                _REJECTED.add((model, rejected))
                params[rejected] = None
                shown.pop(rejected, None)
                log.warn(f"{model} rejects {rejected}: asking again without it")
        ms = int((time.perf_counter() - started) * 1000)
        text, usage = _text(getattr(reply, "content", "")), _usage(reply)
        total = self.usage.setdefault(agent, {"calls": 0, "input_tokens": 0, "output_tokens": 0,
                                              "reasoning_tokens": 0, "ms": 0})
        total["calls"] += 1
        total["ms"] += ms
        for k, v in usage.items():
            total[k] += v
        log.llm_response(agent, model, text, usage, ms, call_no)
        self._save(call_no, agent, model, shown, system, sent_user, text, usage, ms, "")
        return Reply(text=text, model=model, ms=ms, usage=usage)

    def _save(self, call_no: int, agent: str, model: str, params: dict[str, Any], system: str, user: str,
              text: str, usage: dict[str, int], ms: int, error: str) -> None:
        if self.out_dir is None:
            return
        folder = Path(self.out_dir) / "llm"
        folder.mkdir(parents=True, exist_ok=True)
        body = (f"# {agent}, call {call_no}\n\nmodel: {model} · params: {params} · {ms:,} ms · "
                f"usage: {usage}\n\n## System prompt\n\n{system}\n\n## User message\n\n{user}\n\n"
                + (f"## Error\n\n{error}\n" if error else f"## Reply\n\n{text}\n"))
        (folder / f"{call_no:02d}-{agent}.md").write_text(self._clean(body), encoding="utf-8")
