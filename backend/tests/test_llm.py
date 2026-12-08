"""The LLM client (design 9.5) on a fake chat model: the parameters each agent sends, the fallback when a model
rejects one, usage, and the saved prompts."""
from __future__ import annotations

import pytest

from app import llm
from app.config import get_config


class FakeReply:
    def __init__(self, content, usage=None):
        self.content = content
        self.usage_metadata = usage or {}


class FakeChat:
    """Stands in for ChatOpenAI: remembers how each model was built and answers from a script. A script item that is
    an Exception is raised."""

    built: list[dict] = []
    script: list = []
    messages: list = []

    def __init__(self, **kwargs):
        FakeChat.built.append(kwargs)

    def invoke(self, messages):
        FakeChat.messages.append(messages)
        item = FakeChat.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("SVB_LLM_API_KEY", "sk-test-secret-123")
    monkeypatch.setenv("SVB_LLM_MODEL", "model-x")
    monkeypatch.setenv("SVB_LLM_PROVIDER", "openai")
    monkeypatch.setattr(llm, "_REJECTED", set())
    FakeChat.built, FakeChat.script, FakeChat.messages = [], [], []
    return FakeChat


def client(tmp_path=None):
    return llm.Llm(get_config(), out_dir=tmp_path, factory=FakeChat)


def test_no_key_or_model_means_the_llm_is_unavailable():
    with pytest.raises(llm.LlmUnavailable, match="SVB_LLM_API_KEY"):
        llm.Llm(get_config(), factory=FakeChat)


def test_each_agent_sends_its_settings(fake):
    fake.script = [FakeReply('{"a": 1}'), FakeReply("SQL")]
    c = client()
    c.chat("planner", "SYS", "USER")
    c.chat("sql_author", "SYS", "USER")
    planner, author = fake.built
    assert planner["model"] == "model-x" and planner["temperature"] == 0
    assert planner["reasoning_effort"] == "medium"
    assert planner["model_kwargs"] == {"response_format": {"type": "json_object"}}
    assert author["reasoning_effort"] == "high" and "model_kwargs" not in author
    assert planner["timeout"] == 300 and planner["max_retries"] == 2
    assert fake.messages[0] == [("system", "SYS"), ("user", "USER")]


def test_a_rejected_temperature_of_zero_is_dropped_retried_and_remembered(fake):
    fake.script = [Exception("Unsupported value: 'temperature' does not support 0 with this model."),
                   FakeReply("first"), FakeReply("second")]
    c = client()
    assert c.chat("sql_author", "S", "U").text == "first"
    assert c.chat("sql_author", "S", "U").text == "second"
    assert [("temperature" in b) for b in fake.built] == [True, False, False]


def test_rejected_json_mode_and_reasoning_are_dropped_one_after_the_other(fake):
    fake.script = [Exception("'response_format' of type 'json_object' is not supported"),
                   Exception("Unrecognized request argument supplied: reasoning_effort"), FakeReply("{}")]
    assert client().chat("planner", "S", "U").text == "{}"
    last = fake.built[-1]
    assert "model_kwargs" not in last and "reasoning_effort" not in last and last["temperature"] == 0


def test_any_other_error_is_raised_without_the_key(fake):
    fake.script = [Exception("401 Incorrect API key provided: sk-test-secret-123")]
    with pytest.raises(llm.LlmError) as info:
        client().chat("planner", "S", "U")
    assert "sk-test-secret-123" not in str(info.value) and "401" in str(info.value)


def test_azure_sends_the_key_as_an_api_key_header(fake, monkeypatch):
    monkeypatch.setenv("SVB_LLM_PROVIDER", "azure")
    fake.script = [FakeReply("x")]
    client().chat("verifier", "S", "U")
    assert fake.built[0]["default_headers"] == {"api-key": "sk-test-secret-123"}


def test_reply_text_from_content_parts_and_usage_per_agent(fake):
    usage = {"input_tokens": 100, "output_tokens": 20, "output_token_details": {"reasoning": 5}}
    fake.script = [FakeReply([{"type": "text", "text": "a"}, {"type": "text", "text": "b"}], usage),
                   FakeReply("c", {"input_tokens": 10, "output_tokens": 2})]
    c = client()
    assert c.chat("verifier", "S", "U").text == "ab"
    c.chat("verifier", "S", "U")
    u = c.usage["verifier"]
    assert (u["calls"], u["input_tokens"], u["output_tokens"], u["reasoning_tokens"]) == (2, 110, 22, 5)


def test_history_follows_the_first_user_message(fake):
    fake.script = [FakeReply("fixed")]
    client().chat("sql_author", "S", "U", history=[("assistant", "bad reply"), ("user", "reformat it")])
    assert fake.messages[0] == [("system", "S"), ("user", "U"), ("assistant", "bad reply"), ("user", "reformat it")]


def test_every_prompt_and_reply_is_saved_without_the_key(fake, tmp_path):
    fake.script = [FakeReply("REPLY ONE"), FakeReply("REPLY TWO")]
    c = client(tmp_path)
    c.chat("planner", "SYSTEM TEXT", "USER TEXT")
    c.chat("sql_author", "SYSTEM 2", "USER 2")
    files = sorted(p.name for p in (tmp_path / "llm").iterdir())
    assert files == ["01-planner.md", "02-sql_author.md"]
    text = (tmp_path / "llm" / "01-planner.md").read_text(encoding="utf-8")
    assert "SYSTEM TEXT" in text and "USER TEXT" in text and "REPLY ONE" in text
    assert "sk-test-secret-123" not in text


# ── one model for every agent ────────────────────────────────────────────────────────────────────────────────────

def test_every_agent_uses_the_one_model(fake, monkeypatch):
    monkeypatch.setenv("SVB_LLM_FAST_MODEL", "model-other")          # an old variable left in .env changes nothing
    fake.script = [FakeReply("a"), FakeReply("b"), FakeReply("c")]
    c = client()
    replies = [c.chat(agent, "S", "U") for agent in ("planner", "sql_author", "verifier")]
    assert [b["model"] for b in fake.built] == ["model-x"] * 3
    assert [r.model for r in replies] == ["model-x"] * 3


def test_the_saved_prompt_names_the_model(fake, tmp_path):
    fake.script = [FakeReply("{}")]
    client(tmp_path).chat("planner", "S", "U")
    assert "model: model-x" in (tmp_path / "llm" / "01-planner.md").read_text(encoding="utf-8")
