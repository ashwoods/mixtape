"""The assistant's model and API key: `--assistant NAME` and `MIXTAPE_ASSISTANT_KEY`."""

import datetime

import pytest

pytest.importorskip("pydantic_ai")

from pydantic_ai.profiles import ModelDeprecation  # noqa: E402

from mixtape.interfaces.assistant import models  # noqa: E402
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
    assert model_name("test", key) == "test"  # which takes no key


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
    assert str(raised.value) == "ANTHROPIC_API_KEY and OPENAI_API_KEY are both set"
    assert raised.value.hint == "name the provider, --assistant anthropic or --assistant openai"


@pytest.mark.parametrize(
    ("name", "key", "error", "hint"),
    [
        (
            "auto",
            None,
            "no API key",
            "set MIXTAPE_ASSISTANT_KEY, or ANTHROPIC_API_KEY or OPENAI_API_KEY",
        ),
        (
            "auto",
            "f" * 32,
            "the provider of MIXTAPE_ASSISTANT_KEY cannot be told from its prefix",
            "name it, as in --assistant PROVIDER:MODEL",
        ),
        (
            "openai",
            ANTHROPIC,
            "MIXTAPE_ASSISTANT_KEY is an Anthropic key, not one for openai",
            "use --assistant anthropic or auto, or set a key for openai",
        ),
        (
            "anthropic:claude-opus-5-5",
            OPENAI,
            "MIXTAPE_ASSISTANT_KEY is an OpenAI key, not one for anthropic",
            "use --assistant openai or auto, or set a key for anthropic",
        ),
        (  # the gateway takes its own key, not the provider's
            "gateway/anthropic:claude-sonnet-5-5",
            ANTHROPIC,
            "MIXTAPE_ASSISTANT_KEY is an Anthropic key, not one for gateway/anthropic",
            "set MIXTAPE_ASSISTANT_KEY to the gateway's key, or use --assistant anthropic",
        ),
        (
            "anthropic",
            "sk-ant-admin01-" + "a" * 40,
            "MIXTAPE_ASSISTANT_KEY is an admin key, which cannot call models",
            "set an API key of the provider's console instead",
        ),
    ],
)
def test_a_key_that_does_not_go_with_the_name_is_refused(
    name: str, key: str | None, error: str, hint: str
) -> None:
    with pytest.raises(AssistantKeyError) as raised:
        model_name(name, key)
    assert (str(raised.value), raised.value.hint) == (error, hint)


def test_the_key_goes_to_the_provider_and_not_to_the_environment() -> None:
    model = build_model("anthropic:claude-sonnet-5-5", ANTHROPIC)
    assert not isinstance(model, str)
    assert model.client.api_key == ANTHROPIC  # type: ignore[attr-defined]
    assert ANTHROPIC not in repr(model)
    model = build_model("openai:gpt-6.2-sol", OPENAI)
    assert not isinstance(model, str)
    assert model.client.api_key == OPENAI  # type: ignore[attr-defined]
    assert build_model("openai:gpt-6.2-sol", None) == "openai:gpt-6.2-sol"


def test_a_gateway_model_gets_the_key_through_the_gateway() -> None:
    key = "pylf_v1_us_" + "g" * 40
    model = build_model("gateway/anthropic:claude-sonnet-5-5", key)
    assert not isinstance(model, str)
    assert "api.anthropic.com" not in str(model.client.base_url)  # type: ignore[attr-defined]


def test_a_provider_pydantic_ai_does_not_know_is_refused_in_its_words() -> None:
    assert build_model("nope:x", OPENAI) == "nope:x"  # for `Agent` to say "Unknown model"


@pytest.mark.parametrize(
    ("today", "verb"),
    [(datetime.date(2026, 12, 1), "retires"), (datetime.date(2027, 1, 1), "retired")],
)
def test_a_deprecated_model_names_its_replacement(
    today: datetime.date, verb: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = "https://example.com"
    old = ModelDeprecation(
        source_url=url, retirement_date=datetime.date(2026, 12, 11), replacement="new"
    )
    profiles = {
        "p:old": {"deprecation": old},
        "p:dated": {"deprecation": ModelDeprecation(source_url=url)},
    }
    monkeypatch.setattr(models, "infer_model_profile", lambda name: profiles.get(name, {}))
    assert deprecation("p:old", today) == (
        f"p:old is deprecated by its provider, which {verb} it on 2026-12-11: it recommends "
        "--assistant p:new"
    )
    assert deprecation("p:dated", today) == "p:dated is deprecated by its provider"
    assert deprecation("p:current", today) is None
