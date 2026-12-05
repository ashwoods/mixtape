"""The samples of http.md: see tests/doc_samples.py."""

from tests.doc_samples import Sample, not_run, prints, run

PAGE = "http.md"

SAMPLES: list[Sample] = [
    not_run(PAGE, "uv", "uv pip install 'mixtape[http]'", "installs packages"),
    run(
        PAGE,
        "serve",
        "^mixtape run --http 8047 examples/demo.py:Demo",
        hangs=True,
        timeout=6,
        exact=True,
    ),
    run(
        PAGE,
        "serve-studio",
        "^mixtape run --http 8047 examples/studio.py:Studio",
        hangs=True,
        timeout=6,
        exact=True,
    ),
    run(
        PAGE,
        "serve-studio-preview",
        "^mixtape run --http 8047 examples/studio_preview.py:StudioPreview",
        hangs=True,
        timeout=6,
        exact=True,
        elements=("mixtapesink",),
    ),
    run(
        PAGE,
        "reads",
        "--set vol.volume=0.25",
        expect=(
            '{"name":"Player","features":[],"commands":{"pause":{"name":"pause","description"',
            '"links":[{"source":"audiotestsrc0","source_pad":"src","sink":"vol"',
            '{"qos":false,"mute":false,"volume":0.25,"volume-full-range":0.25}',
            '{"state":"playing","position":',
        ),
    ),
    run(PAGE, "expose", "api/commands/expose", exact=True),
    run(PAGE, "patch-and-pause", '"volume": 0.5, "mute": true', exact=True),
    run(PAGE, "alias-and-command", "shout", exact=True),
    run(
        PAGE,
        "errors",
        '{"volume": 11}',
        expect=(
            'Invalid value for \'vol.volume\': Input should be less than or equal to 10","errors"',
            '"errors":[{"type":"less_than_equal"',
            """{"detail":"Unknown element 'nosuch'","code":"unknown_name","hint":null} 404""",
            """{"detail":"'state' is read-only","code":"not_writable","hint":null} 422""",
            "Invalid arguments for 'seek': position: Input should be greater than or equal to 0",
            'EOS needs a playing pipeline that is not at its EOS","code":"command_failed"',
        ),
    ),
    run(PAGE, "hint", "-d '{\"volum\": 1}'", exact=True),
    run(PAGE, "unavailable", "examples/lib_available.py:Recorder", exact=True),
    run(PAGE, "pipeline-error", "missing.mp4", exact=True),
    prints(
        PAGE,
        "events-client",
        "examples/http_events.py",
    ),
    prints(
        PAGE,
        "events-shape",
        "examples/http_shape.py",
    ),
    run(PAGE, "schema", "api/schema/ws", exact=True),
    run(PAGE, "bind-warning", "0.0.0.0:8047", exact=True),
    run(
        PAGE,
        "origin-and-host",
        "evil.example",
        expect=(
            """does not match Host '127.0.0.1:8047'","code":"forbidden","hint":null} 403""",
            """{"detail":"Host 'evil.example' is not allowed","code":"forbidden","hint":null}""",
            '{"state":"playing","position":',
        ),
    ),
    run(
        PAGE,
        "allow-host",
        "--allow-host box.example",
        expect=(
            '{"state":"playing","position":',
            """Host 'other.example' is not allowed","code":"forbidden","hint":null} 403""",
        ),
    ),
    prints(
        PAGE,
        "serve-in-code",
        "examples/http_serve.py",
    ),
]
