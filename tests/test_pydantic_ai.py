"""`mixtape.interfaces.assistant` uses pydanticAI's API, which moves fast between its minor
releases (the `assistant` extra allows any 2.x from 2.77): this says by name what a release
moved or dropped, apart from the import errors of the assistant's tests. It also says when a
provider deprecates one of mixtape's default models. The weekly workflow (models.yml) runs it
with pydanticAI's newest release."""

import importlib

import pytest

pytest.importorskip("pydantic_ai")

from mixtape.interfaces.assistant.models import DEFAULT_MODELS, deprecation  # noqa: E402

USED = {
    "pydantic_ai": (
        "Agent",
        "AgentRunResultEvent",
        "ApprovalRequired",
        "FunctionToolCallEvent",
        "FunctionToolResultEvent",
        "PartDeltaEvent",
        "PartStartEvent",
        "RunContext",
    ),
    "pydantic_ai.capabilities": ("HandleDeferredToolCalls",),
    "pydantic_ai.messages": ("ModelMessage", "TextPart", "TextPartDelta", "ToolCallPart"),
    "pydantic_ai.models": ("Model", "infer_model", "infer_model_profile"),
    "pydantic_ai.providers": ("Provider", "infer_provider_class"),
    "pydantic_ai.providers.gateway": ("gateway_provider",),
    "pydantic_ai.tools": ("DeferredToolRequests", "DeferredToolResults", "ToolDenied"),
    "pydantic_ai.usage": ("UsageLimits",),
    "pydantic_ai.models.function": ("AgentInfo", "DeltaToolCall", "FunctionModel"),
}


@pytest.mark.parametrize("module", sorted(USED))
def test_pydantic_ai_still_has_what_the_assistant_imports(module: str) -> None:
    try:
        found = importlib.import_module(module)
    except ImportError as exc:
        pytest.fail(f"{module} is gone ({exc}): change the imports of mixtape/interfaces/assistant")
    missing = [name for name in USED[module] if not hasattr(found, name)]
    assert not missing, f"{module} has no {', '.join(missing)}: see mixtape/interfaces/assistant"


@pytest.mark.parametrize("provider", sorted(DEFAULT_MODELS))
def test_the_default_models_are_not_deprecated(provider: str) -> None:
    name = f"{provider}:{DEFAULT_MODELS[provider]}"
    assert (text := deprecation(name)) is None, (
        f"{text}. Change DEFAULT_MODELS in mixtape/interfaces/assistant/models.py, the docs that "
        "name it, and add a line to the Changelog"
    )
