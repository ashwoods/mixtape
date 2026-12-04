"""The Studio of examples/studio.py served with an assistant on a scripted model, for the
`assistant-answer` shot of scripts/screenshots: it answers its question (ASK there) the way a
real model does, with no network or API key. Prints `{"url": ...}` when it serves, like `--json`.

python3 scripts/screenshot_assistant.py
"""

import asyncio
import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "examples")]

from studio import Studio  # noqa: E402

from mixtape.interfaces.assistant import Assistant  # noqa: E402
from mixtape.interfaces.http import serve  # noqa: E402

STEPS: list[str | tuple[str, dict[str, Any]]] = [
    ("api", {"method": "GET", "path": "/api/properties"}),
    ("api", {"method": "PATCH", "path": "/api/properties", "body": {"gain": 0.4}}),
    "The ticks come from `tone` through `vol`, and **gain** is `vol.volume`: it was 1, the "
    "level they are made at. I set it to **0.4**, about 8 dB quieter; the slider under "
    "Properties moved with it.\n\nUndo sets it back to 1.",
]


async def answer(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[Any]:
    """The next step, by how many requests of this turn came before it."""
    sent = sum(1 for m in messages if m.kind == "request") - 1
    step = STEPS[min(sent, len(STEPS) - 1)]
    if isinstance(step, str):
        for word in step.split(" "):
            yield word + " "
    else:
        name, args = step
        yield {0: DeltaToolCall(name, json.dumps(args), tool_call_id=f"call-{sent}")}


async def main() -> None:
    player = Studio.from_description()
    assistant = Assistant(player, FunctionModel(stream_function=answer, model_name="scripted"))
    async with player, serve(player, "127.0.0.1", 0, assistant=assistant) as listening:
        await player.play()
        print(json.dumps({"url": listening.url}), flush=True)
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
