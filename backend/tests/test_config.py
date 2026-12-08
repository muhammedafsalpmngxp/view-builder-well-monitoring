"""Retry budgets: settings.yaml is the default; SVB_MAX_AUTHOR_CALLS / SVB_MAX_VERIFIER_REPAIRS in .env override it."""
from __future__ import annotations

import pytest

from app.config import get_config, reset_config


def budget():
    reset_config()
    return get_config().settings.budget


def test_budgets_come_from_settings_by_default():
    b = budget()
    assert (b.max_author_calls, b.max_verifier_repairs, b.total_author_calls) == (4, 2, 6)


def test_env_values_override_the_settings(monkeypatch):
    monkeypatch.setenv("SVB_MAX_AUTHOR_CALLS", "6")
    monkeypatch.setenv("SVB_MAX_VERIFIER_REPAIRS", "0")
    b = budget()
    assert (b.max_author_calls, b.max_verifier_repairs, b.total_author_calls) == (6, 0, 6)


def test_one_override_leaves_the_other_alone(monkeypatch):
    monkeypatch.setenv("SVB_MAX_VERIFIER_REPAIRS", " 3 ")
    b = budget()
    assert (b.max_author_calls, b.max_verifier_repairs) == (4, 3)


@pytest.mark.parametrize("value", ["", "   "])
def test_a_blank_value_means_settings(monkeypatch, value):
    monkeypatch.setenv("SVB_MAX_AUTHOR_CALLS", value)
    assert budget().max_author_calls == 4


@pytest.mark.parametrize("value", ["four", "2.5", "-"])
def test_a_value_that_is_not_a_whole_number_is_refused_by_name(monkeypatch, value):
    monkeypatch.setenv("SVB_MAX_AUTHOR_CALLS", value)
    with pytest.raises(ValueError, match="SVB_MAX_AUTHOR_CALLS"):
        budget()


def test_the_author_needs_at_least_one_call(monkeypatch):
    monkeypatch.setenv("SVB_MAX_AUTHOR_CALLS", "0")
    with pytest.raises(ValueError, match="SVB_MAX_AUTHOR_CALLS"):
        budget()


def test_verifier_repairs_cannot_be_negative(monkeypatch):
    monkeypatch.setenv("SVB_MAX_VERIFIER_REPAIRS", "-1")
    with pytest.raises(ValueError, match="SVB_MAX_VERIFIER_REPAIRS"):
        budget()
