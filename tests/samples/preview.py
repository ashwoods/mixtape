"""The samples of preview.md: see tests/doc_samples.py.

They need the element mixtapesink, which scripts/check builds and puts on GST_PLUGIN_PATH: they
skip where it is not found.
"""

from tests.doc_samples import Sample, not_run, prints, run

PAGE = "preview.md"
SINK = ("mixtapesink",)

SAMPLES: list[Sample] = [
    not_run(PAGE, "brew", "^brew install gstreamer", "installs system packages and mixtape-sink"),
    not_run(PAGE, "wheels", "^uv venv\n", "creates a venv and installs packages"),
    not_run(PAGE, "apt", "^sudo apt install gstreamer1.0-plugins-bad", "installs system packages"),
    run(PAGE, "found", "mixtape inspect mixtapesink", elements=SINK, exact=True),
    not_run(
        PAGE,
        "plugin-path",
        "export GST_PLUGIN_PATH=",
        "needs the package mixtape-sink, which the tests' venv does not install: they build the"
        " plugin and put it on GST_PLUGIN_PATH instead",
    ),
    not_run(
        PAGE,
        "plugin-path-wheels",
        "export GST_PLUGIN_PATH_1_0=",
        "needs the package mixtape-sink, as plugin-path does",
    ),
    run(
        PAGE,
        "first-run",
        "audiotestsrc ! s.audio",
        hangs=True,
        timeout=6,
        exact=True,
        elements=SINK,
    ),
    run(PAGE, "viewers", 'grep -o \'"viewers"', elements=SINK, exact=True),
    run(PAGE, "inspect", 'mixtape inspect "mixtapesink name=s"', elements=SINK, exact=True),
    run(
        PAGE,
        "pads",
        "gst-inspect-1.0 mixtapesink",
        needs=("gst-inspect-1.0",),
        elements=SINK,
        exact=True,
    ),
    run(
        PAGE,
        "several",
        '^mixtape run --http 8047 "videotestsrc is-live=true pattern=smpte',
        hangs=True,
        timeout=6,
        exact=True,
        elements=SINK,
    ),
    run(
        PAGE,
        "audio-only",
        "audiotestsrc is-live=true wave=ticks ! mixtapesink name=tone",
        hangs=True,
        timeout=6,
        exact=True,
        elements=SINK,
    ),
    run(
        PAGE,
        "file",
        "filesink location=/tmp/clip.avi",
        hangs=True,
        timeout=6,
        exact=True,
        elements=(*SINK, "jpegenc", "avimux", "avidemux", "jpegdec"),
    ),
    run(
        PAGE,
        "branch",
        "mixtape call 8047 branch",
        exact=True,
        elements=(*SINK, "edgetv"),
    ),
    run(PAGE, "without-http", "num-buffers=30 ! mixtapesink", elements=SINK, exact=True),
    prints(PAGE, "player", "examples/preview_player.py", elements=SINK),
    prints(PAGE, "client", "examples/preview_client.py", elements=SINK),
    not_run(PAGE, "ssh", "ssh -L 8047", "needs a machine to log in to"),
]
