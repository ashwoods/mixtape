"""The samples of troubleshooting.md: see tests/doc_samples.py."""

from tests.doc_samples import Sample, not_run, run

PAGE = "troubleshooting.md"

SAMPLES: list[Sample] = [
    run(PAGE, "gi", "python3 -c 'import gi; gi.require_version("),
    not_run(PAGE, "wheels-venv", "^uv venv\n", "creates a venv and installs packages"),
    run(
        PAGE,
        "inspect-x264enc",
        "mixtape inspect x264enc",
        elements=("x264enc",),
        exact=True,
    ),
    run(PAGE, "x264enc", "gst-inspect-1.0 --exists x264enc", elements=("x264enc",), exact=True),
    not_run(PAGE, "sink-extra", "uv pip install 'mixtape[sink]'", "installs packages"),
    run(
        PAGE,
        "mixtapesink",
        "mixtape inspect mixtapesink",
        elements=("mixtapesink",),
        exact=True,
    ),
    run(PAGE, "port", "python3 -m http.server 8047", exact=True),
    run(
        PAGE,
        "cannot-reach",
        "^mixtape get 8047 vol.volume; echo",
        # the reason after the URL is the system's: [Errno 61] on macOS, 111 on Linux
        expect=(
            "error: cannot reach http://127.0.0.1:8047: [Errno ",
            "] Connection refused: is `mixtape run --http PORT` running there?\nexit status 1\n1.0",
        ),
    ),
]
