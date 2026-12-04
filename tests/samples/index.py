"""The samples of index.md: see tests/doc_samples.py."""

from tests.doc_samples import Sample, not_run, output, prints, run

PAGE = "index.md"

SAMPLES: list[Sample] = [
    not_run(PAGE, "installer", "install.sh | sh", "installs uv and mixtape on this machine"),
    not_run(PAGE, "installer-extras", "| env MIXTAPE_EXTRAS=", "installs uv and mixtape"),
    not_run(PAGE, "uninstall", "^uv tool uninstall", "removes mixtape from this machine"),
    not_run(PAGE, "installer-read", "install.sh | less", "needs a terminal and the network"),
    not_run(PAGE, "installer-verify", "^gh release download", "needs a release and the network"),
    not_run(PAGE, "brew", "brew install gstreamer", "installs system packages"),
    not_run(PAGE, "apt", "sudo apt install python3-gi", "installs system packages"),
    run(PAGE, "gi", "python3 -c 'import gi; gi.require_version("),
    not_run(PAGE, "uv-macos", '^uv venv --system-site-packages --python "$(brew', "creates a venv"),
    not_run(PAGE, "uv-ubuntu", "^uv venv --system-site-packages --python /usr", "creates a venv"),
    not_run(PAGE, "wheels-tool", "^uv tool install", "installs a tool from PyPI"),
    not_run(
        PAGE,
        "wheels-uvx",
        "^uvx --from",
        "downloads GStreamer's wheels (320 MB) into a new environment",
    ),
    not_run(PAGE, "wheels-venv", "^uv venv\n", "creates a venv and installs packages"),
    not_run(PAGE, "pip", "^python3 -m venv", "creates a venv and installs packages"),
    not_run(PAGE, "clone", "git clone", "clones the repository the tests run in"),
    not_run(PAGE, "editable", "^uv pip install -e", "installs the checkout the tests run in"),
    run(PAGE, "first-run", 'mixtape run "videotestsrc num-buffers=60', exact=True),
    run(PAGE, "failure", 'mixtape run "videotestsrc ! nosuchelement"', exact=True),
    not_run(PAGE, "http", "autovideosink", "opens a video window"),
    output(
        PAGE,
        "http-serving",
        "Serving on http://127.0.0.1:8047",
        'mixtape run --http 8047 "videotestsrc is-live=true ! fakesink"',
        hangs=True,
        timeout=6,
        exact=True,
    ),
    run(
        PAGE,
        "studio-preview",
        "^mixtape run --http 8047 examples/studio_preview.py:StudioPreview",
        hangs=True,
        timeout=6,
        elements=("mixtapesink",),
    ),
    prints(
        PAGE,
        "hello",
        "examples/hello.py",
    ),
]
