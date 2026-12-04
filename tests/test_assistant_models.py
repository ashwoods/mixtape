"""The assistant's model and API key: `--assistant NAME` and `MIXTAPE_ASSISTANT_KEY`."""

import datetime

import pytest

pytest.importorskip("pydantic_ai")

from mixtape.interfaces.assistant.models import (  # noqa: E402
    AssistantKeyError,
    build_model,
    deprecation,
    key_provider,
    model_name,
)

ANTHROPIC = "sk-ant-api03-" + "a" * 40
OPENAI = "sk-proj-" + "b" * 40


@pytest.fixture(autouse=True)
def no_provider_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "MIXTAPE_ASSISTANT_KEY"):
        monkeypatch.delenv(variable, raising=False)


@pytest.mark.parametrize(
    ("key", "provider"),
    [
        (ANTHROPIC, "anthropic"),
        (OPENAI, "openai"),
        ("sk-svcacct-" + "c" * 40, "openai"),
        ("sk-" + "d" * 20 + "T3BlbkFJ" + "d" * 20, "openai"),  # a legacy OpenAI key
        ("sk-" + "e" * 32, None),  # DeepSeek's, and many other providers'
        ("f" * 32, None),  # Mistral's
    ],
)
def test_the_provider_of_a_key_is_told_by_its_prefix(key: str, provider: str | None) -> None:
    assert key_provider(key) == provider


@pytest.mark.parametrize("key", ["sk-ant-admin01-" + "a" * 40, "sk-admin-" + "b" * 40])
def test_an_admin_key_is_refused(key: str) -> None:
    with pytest.raises(AssistantKeyError, match="is an admin key, which cannot call models"):
        key_provider(key)


@pytest.mark.parametrize(
    ("name", "key", "model"),
    [
        ("anthropic", None, "anthropic:claude-sonnet-5-5"),
        ("openai", None, "openai:gpt-6.2-sol"),
        ("auto", ANTHROPIC, "anthropic:claude-sonnet-5-5"),
        ("auto", OPENAI, "openai:gpt-6.2-sol"),
        ("anthropic:claude-opus-5-5", ANTHROPIC, "anthropic:claude-opus-5-5"),
        ("openai-responses:gpt-6.2-astra", OPENAI, "openai-responses:gpt-6.2-astra"),
        ("openai", "sk-" + "e" * 32, "openai:gpt-6.2-sol"),  # a prefix it cannot tell
        ("test", ANTHROPIC, "test"),
    ],
)
def test_a_name_is_resolved(name: str, key: str | None, model: str) -> None:
    assert model_name(name, key) == model


def test_auto_takes_the_only_provider_variable_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    assert model_name("auto", None) == "openai:gpt-6.2-sol"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    with pytest.raises(AssistantKeyError) as raised:
        model_name("auto", None)
    assert str(raised.value) == (
        "ANTHROPIC_API_KEY and OPENAI_API_KEY are both set: name the provider, "
        "--assistant anthropic or --assistant openai"
    )


@pytest.mark.parametrize(
    ("name", "key", "error"),
    [
        (
            "auto",
            None,
            "no API key: set MIXTAPE_ASSISTANT_KEY, or ANTHROPIC_API_KEY or OPENAI_API_KEY",
        ),
        (
            "auto",
            "f" * 32,
            "the provider of MIXTAPE_ASSISTANT_KEY cannot be told from its prefix: name it, as "
            "in --assistant PROVIDER:MODEL",
        ),
        ("openai", ANTHROPIC, "MIXTAPE_ASSISTANT_KEY is an Anthropic key, not one of openai"),
        (
            "anthropic:claude-opus-5-5",
            OPENAI,
            "MIXTAPE_ASSISTANT_KEY is an OpenAI key, not one of anthropic",
        ),
    ],
)
def test_a_key_that_does_not_go_with_the_name_is_refused(
    name: str, key: str | None, error: str
) -> None:
    with pytest.raises(AssistantKeyError) as raised:
        model_name(name, key)
    assert str(raised.value) == error


def test_the_key_goes_to_the_provider_and_not_to_the_environment() -> None:
    model = build_model("anthropic:claude-sonnet-5-5", ANTHROPIC)
    assert not isinstance(model, str)
    assert model.client.api_key == ANTHROPIC  # type: ignore[attr-defined]
    assert ANTHROPIC not in repr(model)
    model = build_model("openai:gpt-6.2-sol", OPENAI)
    assert not isinstance(model, str)
    assert model.client.api_key == OPENAI  # type: ignore[attr-defined]
    assert build_model("openai:gpt-6.2-sol", None) == "openai:gpt-6.2-sol"


def test_a_deprecated_model_names_its_replacement() -> None:
    before = datetime.date(2026, 12, 1)
    assert deprecation("openai:gpt-5", before) == (
        "openai:gpt-5 is deprecated by its provider, which retires it on 2026-12-11: it "
        "recommends --assistant openai:gpt-6.1-sol"
    )
    assert deprecation("anthropic:claude-sonnet-4-5", before) == (
        "anthropic:claude-sonnet-4-5 is deprecated by its provider, which retired it on "
        "2026-11-30: it recommends --assistant anthropic:claude-sonnet-5-5"
    )
    assert deprecation("anthropic:claude-sonnet-5-5") is None
