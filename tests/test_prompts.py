"""The prompt files and the placeholders the code fills (design 9)."""
from __future__ import annotations

import pytest

from sqlviewbuilder import prompts
from sqlviewbuilder.prompts import PromptError


def test_the_project_prompt_files_match_the_code():
    prompts.check()


def test_system_prompt_is_the_file_then_the_rules():
    text = prompts.system("verifier", "RULE ONE")
    assert text.startswith("# Role")
    assert text.endswith(prompts.RULES_HEADING + "RULE ONE\n")


def test_message_fills_every_placeholder():
    text = prompts.message("reformat", ERROR="no marker")
    assert "no marker" in text and "{" not in text


def test_message_without_a_value_raises():
    with pytest.raises(PromptError, match="ERRORS"):
        prompts.message("planner_retry")


def test_a_template_with_an_unknown_placeholder_stops_start_up(tmp_home):
    path = tmp_home / "prompts" / "messages.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("{ERRORS}", "{ERRORS} {EXTRA}"), encoding="utf-8")
    with pytest.raises(PromptError, match="planner_retry"):
        prompts.check()


def test_a_missing_template_stops_start_up(tmp_home):
    path = tmp_home / "prompts" / "messages.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("reformat_json:", "other_key:"), encoding="utf-8")
    with pytest.raises(PromptError, match="reformat_json"):
        prompts.check()


def test_a_system_prompt_may_not_hold_a_placeholder(tmp_home):
    path = tmp_home / "prompts" / "planner.md"
    path.write_text(path.read_text(encoding="utf-8") + "\n{REQUEST}\n", encoding="utf-8")
    with pytest.raises(PromptError, match="planner.md"):
        prompts.check()
