"""The samples of README.md: see tests/doc_samples.py."""

from tests.doc_samples import RUST_TRACERS, Sample, not_run, output, run

PAGE = "README.md"

SAMPLES: list[Sample] = [
    not_run(PAGE, "installer", "install.sh | sh", "installs uv and mixtape on this machine"),
    not_run(PAGE, "installer-extras", "| env MIXTAPE_EXTRAS=", "installs uv and mixtape"),
    not_run(PAGE, "uninstall", "^uv tool uninstall", "removes mixtape from this machine"),
    not_run(PAGE, "installer-read", "install.sh | less", "needs a terminal and the network"),
    not_run(PAGE, "installer-verify", "^gh release download", "needs a release and the network"),
    not_run(PAGE, "brew", "^brew install gstreamer", "installs system packages"),
    not_run(PAGE, "wheels-tool", "^uv tool install", "installs a tool from PyPI"),
    not_run(
        PAGE,
        "wheels-uvx",
        "^uvx --from",
        "downloads GStreamer's wheels (320 MB) into a new environment",
    ),
    not_run(PAGE, "wheels-venv", "^uv venv\n", "creates a venv and installs packages"),
    not_run(PAGE, "apt", "^sudo apt install python3-gi", "installs system packages"),
    not_run(PAGE, "pip", "^python3 -m venv", "creates a venv and installs packages"),
    not_run(PAGE, "clone", "git clone", "clones the repository the tests run in"),
    not_run(PAGE, "editable", "^uv pip install -e", "installs the checkout the tests run in"),
    run(PAGE, "first-run", 'mixtape run "videotestsrc num-buffers=60', exact=True),
    not_run(PAGE, "http-perf", "mixtape run --http 8047 --feature perf", "opens a video window"),
    output(
        PAGE,
        "http-serving",
        "Serving on http://127.0.0.1:8047",
        'mixtape run --http 8047 --feature perf "videotestsrc is-live=true ! fakesink"',
        hangs=True,
        timeout=10,
        exact=True,
        elements=RUST_TRACERS,  # perf's warning of a missing one is in the output
    ),
    run(
        PAGE,
        "studio-preview",
        "^mixtape run --http 8047 examples/studio_preview.py:StudioPreview",
        hangs=True,
        timeout=6,
        elements=("mixtapesink",),
    ),
    not_run(PAGE, "check", "^scripts/check", "runs this test suite"),
]
