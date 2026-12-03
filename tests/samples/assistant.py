"""The samples of assistant.md: see tests/doc_samples.py. The model `test` is pydanticAI's own,
which needs no key and no network: the blocks that name a real model are not run."""

from tests.doc_samples import Sample, not_run, run

PAGE = "assistant.md"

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
        "--assistant anthropic:claude-sonnet-4-5",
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
            "error: --assistant openai:gpt-5: Set the `OPENAI_API_KEY` environment variable",
            "\nexit status 2",
        ),
    ),
]
