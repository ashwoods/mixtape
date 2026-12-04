"""The samples of assistant.md: see tests/doc_samples.py. The model `test` is pydanticAI's own,
which needs no key and no network. The blocks that chat with a real model are not run; the ones
that start a real model or refuse a key run with made-up keys, which nothing sends before a chat.
The commands that need the keys unset say so with `env -u`, as a machine may have its own."""

from tests.doc_samples import Sample, not_run, run

PAGE = "assistant.md"
KEY = "MIXTAPE_ASSISTANT_KEY"
ANT_KEY = f"{KEY}=sk-ant-api03-not-a-real-key"

SAMPLES: list[Sample] = [
    not_run(
        PAGE,
        "uv",
        "uv pip install 'mixtape[assistant]'",
        "installs packages; the tests run in a venv that has them",
    ),
    not_run(
        PAGE,
        "start",
        "--assistant anthropic --feature perf",
        "needs an Anthropic API key and the network",
    ),
    run(
        PAGE,
        "test-model",
        "^mixtape run --http 8047 --assistant test --timeout 2",
        exact=True,
    ),
    run(PAGE, "needs-http", "^mixtape run --assistant test", exact=True),
    run(PAGE, "not-loopback", "--http 0.0.0.0:8047 --assistant test", exact=True),
    run(
        PAGE,
        "bad-model",
        "--assistant nope:x",
        # the reason after the model's name is pydanticAI's, which can change with its version
        expect=(
            "error: --assistant nope:x: Unknown model: nope:x\nexit status 2\n",
            "error: --assistant openai: Set the `OPENAI_API_KEY` environment variable",
            "\nexit status 2",
        ),
    ),
    run(
        PAGE,
        "key-wins",
        f"^OPENAI_API_KEY=sk-proj-another-key {ANT_KEY} mixtape run --http 8047 --assistant auto ",
        exact=True,
    ),
    run(PAGE, "key-refused", f"^{ANT_KEY} mixtape run --http 8047 --assistant openai ", exact=True),
    run(PAGE, "auto", f"^{ANT_KEY} mixtape run --http 8047 --assistant auto", exact=True),
    run(PAGE, "auto-errors", f"^env -u {KEY} -u ANTHROPIC_API_KEY", exact=True),
    run(
        PAGE,
        "deprecated",
        "--assistant anthropic:claude-3-5-sonnet-20240620",
        # the replacement is what pydanticAI knows of the model, which can change with its version
        expect=(
            "warning: anthropic:claude-3-5-sonnet-20240620 is deprecated by its provider, which",
            "retired it on 2025-10-28: it recommends --assistant anthropic:",
            "Assistant: anthropic:claude-3-5-sonnet-20240620\nTimeout: stopping (EOS)…",
            "\nexit status 124",
        ),
    ),
]
