"""Subjects, rules text and `rules sync` (design 10)."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from sqlviewbuilder import rules
from sqlviewbuilder.rules import NoRules, SyncEntry, apply_changes


def test_pick_area_by_keyword_and_by_hint():
    assert rules.pick_area("Show FLAFs pending by month").name == "flaf"
    assert rules.pick_area("anything at all", hint="FLAF").name == "flaf"


def test_pick_area_needs_a_whole_word_match():
    with pytest.raises(NoRules, match="names no subject"):
        rules.pick_area("flafing around with crew revenue")


def test_unknown_hint_names_the_subjects_that_exist():
    with pytest.raises(NoRules, match="flaf"):
        rules.pick_area("x", hint="crew")


def test_a_tie_between_subjects_stops_the_run(tmp_home):
    index = yaml.safe_load((tmp_home / "rules" / "index.yaml").read_text(encoding="utf-8"))
    index["areas"]["pegging"] = {"title": "Pegging", "keywords": ["pegging"], "files": []}
    (tmp_home / "rules" / "index.yaml").write_text(yaml.safe_dump(index), encoding="utf-8")
    rules.index.cache_clear()
    with pytest.raises(NoRules, match="several subjects"):
        rules.pick_area("flaf and pegging")
    assert rules.pick_area("flaf flafs and pegging").name == "flaf"


def test_rules_text_heads_each_file_with_its_name():
    text = rules.rules_text(rules.area("flaf"))
    assert text.startswith("<!-- rules file: areas/flaf.md -->\n# FLAF charts")


def test_a_missing_rules_file_stops_the_run(tmp_home):
    with pytest.raises(NoRules, match="rules sync"):
        rules.rules_text(rules.area("flaf"))


MASTER = """# Title

## 1. Intro
Run the self-check and reply in the layout of §18.

### 1.1 Old part
old text
#### deeper
deeper text

### 1.2 Kept part
kept

## 18. Reply format
the layout

## 19. Self-check
check
"""


def test_apply_changes_replaces_a_section_and_its_subsections_and_removes_another():
    entry = SyncEntry.model_validate({
        "master": "m", "copy": "c",
        "replace_sections": [{"heading": "### 1.1 Old part", "text": "### 1.1 New part\n\nnew text\n"},
                             {"heading": "## 18. Reply format", "text": ""}],
        "replace_text": [{"find": "in the layout of §18.", "replace": "in the prompt's layout."}],
    })
    text, missing = apply_changes(MASTER, entry)
    assert missing == []
    assert text == ("# Title\n\n## 1. Intro\nRun the self-check and reply in the prompt's layout.\n\n"
                    "### 1.1 New part\n\nnew text\n\n### 1.2 Kept part\nkept\n\n## 19. Self-check\ncheck\n")


def test_apply_changes_reports_what_it_cannot_find():
    entry = SyncEntry.model_validate({"master": "m", "copy": "c",
                                      "replace_sections": [{"heading": "## 99. Nope", "text": ""}],
                                      "replace_text": [{"find": "absent", "replace": "x"}]})
    _text, missing = apply_changes(MASTER, entry)
    assert missing == ["section '## 99. Nope'", "text 'absent'"]


def test_sync_check_reports_without_writing_then_sync_writes(tmp_home, tmp_path):
    master = tmp_path / "master.md"
    master.write_text(MASTER, encoding="utf-8")
    index = yaml.safe_load((tmp_home / "rules" / "index.yaml").read_text(encoding="utf-8"))
    index["areas"]["flaf"]["sync"] = [{"master": str(master), "copy": "areas/flaf.md",
                                       "replace_sections": [{"heading": "## 18. Reply format", "text": ""}]}]
    (tmp_home / "rules" / "index.yaml").write_text(yaml.safe_dump(index), encoding="utf-8")
    rules.index.cache_clear()
    copy = tmp_home / "rules" / "areas" / "flaf.md"

    [checked] = rules.sync("flaf", check=True)
    assert checked.changed and not copy.exists()
    [written] = rules.sync("flaf")
    assert written.changed and "## 18. Reply format" not in copy.read_text(encoding="utf-8")
    [again] = rules.sync("flaf", check=True)
    assert not again.changed


def test_the_project_copy_of_flaf_md_matches_its_master():
    entries = rules.area("flaf").sync
    if not all(Path(e.master).exists() for e in entries):
        pytest.skip("the master rules file is not on this machine")
    for result in rules.sync("flaf", check=True):
        assert result.missing == []
        assert not result.changed, f"{result.copy} differs from its master: run `python -m sqlviewbuilder rules sync`"
