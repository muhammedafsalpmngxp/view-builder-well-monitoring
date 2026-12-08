"""The command line: validate and rules check (no database, no model)."""
from __future__ import annotations

from sqlviewbuilder.__main__ import main

from conftest import FIXTURES


def test_validate_passes_a_template_and_refuses_an_attack(capsys):
    assert main(["validate", str(FIXTURES / "sql_good" / "A-chart.sql")]) == 0
    attack = sorted((FIXTURES / "sql_attack").glob("*.sql"))[0]
    assert main(["validate", str(attack)]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_doctor_reports_missing_settings_without_values(capsys):
    assert main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "FAIL LLM settings" in out and "not ready" in out
