"""Which model the assistant runs, and with which API key: `--assistant NAME`, where NAME is a
pydanticAI model name such as `anthropic:claude-sonnet-5-5`, a provider for mixtape's default
model of it (`anthropic`, `openai`), or `auto` for the provider of the key.

The key is `MIXTAPE_ASSISTANT_KEY` when it is set, and goes to the provider's client only: else
pydanticAI reads the provider's own variable, such as `ANTHROPIC_API_KEY`."""

import datetime
import os
from typing import Any

from pydantic_ai.models import Model, infer_model, infer_model_profile
from pydantic_ai.providers import Provider, infer_provider_class

KEY_VARIABLE = "MIXTAPE_ASSISTANT_KEY"
"""The API key of any provider, which wins over the provider's own variable"""

DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-5-5",
    "openai": "gpt-6.2-sol",
}
"""The model of `--assistant PROVIDER`: each provider's everyday tier. A change of one changes
what the assistant costs and answers, so it gets a line in the Changelog. The tests fail once
pydanticAI marks one deprecated, and a weekly workflow runs them with its newest release."""

PROVIDER_VARIABLES = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
"""The variable pydanticAI reads the key of each provider of `DEFAULT_MODELS` from"""

NAMES = {"anthropic": "an Anthropic", "openai": "an OpenAI"}


class AssistantKeyError(ValueError):
    """The API key does not go with the model, or `auto` cannot tell the provider: `hint` says
    what to do instead."""

    def __init__(self, message: str, hint: str | None = None):
        super().__init__(message)
        self.hint = hint


def key_provider(key: str) -> str | None:
    """The provider of `DEFAULT_MODELS` an API key is for, by its prefix, or None when the
    prefix does not tell (a Mistral key has none, and many providers' start with `sk-`). Raises
    AssistantKeyError for an admin key, which cannot call models."""
    if key.startswith(("sk-ant-admin", "sk-admin-")):
        raise AssistantKeyError(
            f"{KEY_VARIABLE} is an admin key, which cannot call models",
            "set an API key of the provider's console instead",
        )
    if key.startswith("sk-ant-api"):
        return "anthropic"
    # a legacy OpenAI key is `sk-` and a body with this marker in it
    if key.startswith(("sk-proj-", "sk-svcacct-")) or (key.startswith("sk-") and "T3BlbkFJ" in key):
        return "openai"
    return None


def model_name(name: str, key: str | None) -> str:
    """The pydanticAI model name of `--assistant NAME`: NAME itself, or `PROVIDER:MODEL` with the
    default model for a provider of `DEFAULT_MODELS`, which `auto` takes from the `key`, or
    without one from the only provider whose own variable is set. Raises AssistantKeyError when
    `auto` cannot tell the provider, or the key is another provider's than NAME's. `test`, the
    model of pydanticAI's tests, takes no key."""
    if name == "test":
        return name
    known = key_provider(key) if key else None
    if name == "auto":
        name = known or _provider_of_environment(key)
    if name in DEFAULT_MODELS:
        name = f"{name}:{DEFAULT_MODELS[name]}"
    provider = name.partition(":")[0]
    if known is not None and not _same_provider(provider, known):
        hint = f"use --assistant {known} or auto, or set a key for {provider}"
        if provider.startswith("gateway/"):
            hint = f"the gateway takes a key of its own: set it, or use --assistant {known}"
        raise AssistantKeyError(
            f"{KEY_VARIABLE} is {NAMES[known]} key, not one for {provider}", hint
        )
    return name


def _provider_of_environment(key: str | None) -> str:
    if key:
        raise AssistantKeyError(
            f"the provider of {KEY_VARIABLE} cannot be told from its prefix",
            "name it, as in --assistant PROVIDER:MODEL",
        )
    found = [name for name, variable in PROVIDER_VARIABLES.items() if os.environ.get(variable)]
    if len(found) == 1:
        return found[0]
    if found:
        variables = " and ".join(PROVIDER_VARIABLES[provider] for provider in found)
        choices = " or ".join(f"--assistant {provider}" for provider in found)
        raise AssistantKeyError(f"{variables} are both set", f"name the provider, {choices}")
    variables = " or ".join(PROVIDER_VARIABLES.values())
    raise AssistantKeyError("no API key", f"set {KEY_VARIABLE}, or {variables}")


def _same_provider(provider: str, other: str) -> bool:
    """Whether two provider names have one client, as `openai-responses` and `openai`. A
    `gateway/` one is the gateway's, which takes its own key. An unknown name is: pydanticAI
    refuses it next, in its own words."""
    if provider.startswith("gateway/"):
        return False
    try:
        return infer_provider_class(provider) is infer_provider_class(other)
    except ValueError:
        return True


def build_model(name: str, key: str | None) -> Model | str:
    """The model of `name` with `key` given to its provider, or the name as it is without a key,
    for pydanticAI to read the provider's variable, and for a provider it does not know, so that
    it refuses it in its own words. Raises pydanticAI's error for a model it cannot make."""
    provider_name = name.partition(":")[0]
    if key is None or name == "test":
        return name
    if not provider_name.startswith("gateway/"):
        try:
            infer_provider_class(provider_name)
        except ValueError:
            return name

    def provider(provider_name: str) -> Provider[Any]:  # pydanticAI's `infer_provider`, keyed
        if provider_name.startswith("gateway/"):
            from pydantic_ai.providers.gateway import gateway_provider

            upstream: Any = provider_name.removeprefix("gateway/")
            return gateway_provider(upstream, api_key=key)
        cls: Any = infer_provider_class(provider_name)
        try:
            return cls(api_key=key)
        except TypeError:  # one that signs in otherwise, as openai-chatgpt
            raise AssistantKeyError(
                f"the {provider_name} provider takes no API key", f"unset {KEY_VARIABLE}"
            ) from None

    return infer_model(name, provider_factory=provider)


def deprecation(name: str, today: datetime.date | None = None) -> str | None:
    """What pydanticAI knows of the retirement of the model `name`, as a sentence, or None."""
    found = infer_model_profile(name).get("deprecation")
    if found is None:
        return None
    text = f"{name} is deprecated by its provider"
    if (date := found.retirement_date) is not None:
        past = date <= (today or datetime.date.today())
        text += f", which {'retired' if past else 'retires'} it on {date.isoformat()}"
    if found.replacement:
        provider = name.partition(":")[0]
        text += f": it recommends --assistant {provider}:{found.replacement}"
    return text
