"""The prompt files (prompts/*.md and prompts/messages.yaml). The code only fills {NAME} placeholders; at start-up
every template's placeholders are checked against the ones the code fills (design 9)."""
from __future__ import annotations

import re
from functools import lru_cache

import yaml

from app.config import get_config

SYSTEM_FILES = ("router", "planner", "sql_author", "verifier")
#: The placeholders each message template must have, exactly.
MESSAGES: dict[str, set[str]] = {
    "planner_request": {"REQUEST", "AREA", "OUTPUTS", "PARAMETERS", "SCHEMA"},
    "planner_retry": {"ERRORS"},
    "author_request": {"SCHEMA", "SPEC", "OUTPUTS", "PARAMETERS", "TEST_RUNS", "LAYOUT"},
    "author_retry": {"ATTEMPT", "MAX", "PREVIOUS", "PROBLEMS", "WARNINGS"},
    "author_final": set(),
    "reformat": {"ERROR"},
    "verifier_request": {"REQUEST", "SPEC", "QUERIES", "CHECKS", "RESULTS", "NOTES"},
    "reformat_json": {"ERROR"},
    "verifier_unclear": set(),
    "router_request": {"REQUEST", "SUBJECTS"},
    "router_retry": {"ERROR", "SUBJECTS"},
}
_PLACEHOLDER = re.compile(r"\{([A-Z][A-Z0-9_]*)\}")
RULES_HEADING = "\n\n---\n\n# BUSINESS RULES\n\nThe rules below decide the business logic. Follow them exactly.\n\n"


class PromptError(ValueError):
    pass


def placeholders(text: str) -> set[str]:
    return set(_PLACEHOLDER.findall(text))


@lru_cache(maxsize=1)
def _load() -> tuple[dict[str, str], dict[str, str]]:
    folder = get_config().path("prompts")
    systems = {name: (folder / f"{name}.md").read_text(encoding="utf-8") for name in SYSTEM_FILES}
    messages = yaml.safe_load((folder / "messages.yaml").read_text(encoding="utf-8")) or {}
    problems = []
    for name, text in systems.items():
        if placeholders(text):
            problems.append(f"prompts/{name}.md has placeholders {sorted(placeholders(text))}; system prompts take none.")
    for key, want in MESSAGES.items():
        if key not in messages:
            problems.append(f"prompts/messages.yaml has no '{key}'.")
            continue
        have = placeholders(str(messages[key]))
        if have != want:
            problems.append(f"messages.yaml '{key}': placeholders {sorted(have)}, the code fills {sorted(want)}.")
    if problems:
        raise PromptError(" ".join(problems))
    return systems, {k: str(v) for k, v in messages.items()}


def check() -> None:
    """Raises PromptError when a prompt file and the code disagree."""
    _load()


def system(name: str, rules_text: str) -> str:
    """A system prompt: the prompt file, then the business rules."""
    return _load()[0][name].rstrip() + RULES_HEADING + rules_text.strip() + "\n"


def plain(name: str) -> str:
    """A system prompt without business rules (the router chooses the rules, so it reads none)."""
    return _load()[0][name].rstrip() + "\n"


def message(key: str, **values: object) -> str:
    template = _load()[1][key]
    missing = MESSAGES[key] - set(values)
    if missing:
        raise PromptError(f"message '{key}' needs {sorted(missing)}")
    return _PLACEHOLDER.sub(lambda m: str(values.get(m.group(1), m.group(0))), template)


def reset() -> None:
    _load.cache_clear()
