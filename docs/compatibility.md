# Compatibility and stability

What mixtape runs on, what needs more than the base install, and what the project promises not
to change. `mixtape --version` prints the versions of mixtape, GStreamer, PyGObject and Python,
for a bug report.

## Versions { #versions }

| What | Version | Where it comes from |
|---|---|---|
| Python | 3.12 or newer | the system: [the venv is made from the Python that has PyGObject](index.md#install). With the `gst` extra on macOS, the venv's own, which uv installs |
| GStreamer | 1.24 or newer | the system, or with the `gst` extra on macOS, 1.28.9 from GStreamer's PyPI wheels |
| PyGObject (`gi`) and gst-python | the system's | the system, or with the `gst` extra, PyGObject 3.50.2 and a gst-python from the same wheels |
| pydantic | 2.11 or newer | PyPI, installed with mixtape |
| Typer | 0.29 (`>=0.29,<0.30`) | PyPI, installed with mixtape |
| FastAPI, uvicorn and websockets | 0.115, 0.29 and 13 or newer | PyPI, with the [`http` extra](http.md) |

CI tests Python 3.12 and GStreamer 1.24 on Ubuntu 24.04, and on macOS Homebrew's current Python
and GStreamer (the job `macOS (Homebrew)`) and the `gst` extra's wheels, with Python 3.13 from uv
(`macOS (uv wheels)`). Python 3.12 and GStreamer 1.24 are the oldest versions in the table. pip
refuses a Python older than 3.12; mixtape does not check the version of GStreamer.

On Linux, and with Homebrew, PyGObject and GStreamer are not on PyPI: install them with Homebrew
or apt, as [Install](index.md#install) says. On macOS, the `gst` extra installs GStreamer's own
wheels, and [Install](index.md#macos-without-homebrew) says what that costs. GStreamer publishes
no wheels for Linux. If Python cannot import them, see
[Troubleshooting](troubleshooting.md#no-module-named-gi).

Two behaviours depend on the GStreamer version:

| Needs | What |
|---|---|
| 1.24 | `unixfdsink` and `unixfdsrc`, which [two processes](two-pipelines.md) use to share frames |
| 1.26 | the `flags` property of the `latency` tracer, so `gst:latency.flags` is a property of the [`gst:latency` feature](cli.md#gstname) |

## Platforms { #platforms }

| Platform | Status |
|---|---|
| Linux | tested on Ubuntu 24.04. Debian 13 or newer has a system Python of 3.12 or newer, and is not tested |
| macOS | tested on macOS 15, with Homebrew's `gstreamer` and with the `gst` extra's wheels |
| Windows | not supported |

The player reads the GStreamer bus through a file descriptor that it adds to the asyncio loop
with `add_reader`, and `mixtape run` handles Unix signals: neither works on Windows
([Threads](concepts.md#threads)).

## gst-plugins-rs { #gst-plugins-rs }

gst-plugins-rs is GStreamer's plugin set written in Rust. Some features need it:

| Plugin | Used by | Without it |
|---|---|---|
| the tracers `queue-levels`, `buffer-lateness` and `pad-push-timings` | [`perf`](features.md#needs): the metrics `queue.*`, `pad.lateness` and `pad.push` | `perf` leaves those metrics out, with a warning; the tests that need them are skipped |
| `webrtcsink` and `webrtcsrc` | [the WebRTC client](webrtc.md) | `no element "webrtcsink"`: see [Troubleshooting](troubleshooting.md#no-element-webrtcsink) |

Homebrew's `gstreamer` and the wheels of the `gst` extra include the Rust plugins. Ubuntu does
not package them: `scripts/build-rs-plugins` builds them with cargo (Rust 1.92 or newer,
gst-plugins-rs 0.15.4) and `GST_PLUGIN_PATH` lets GStreamer find them, as [the WebRTC page](webrtc.md#install) shows.
CI runs both with the plugins and with only Ubuntu's packages.

Other plugins are needed by one example each: `x264enc` (gst-plugins-ugly) by the recorder of
[Measuring performance](perf.md), and libnice for `webrtcbin`.

## The network { #network }

`GET /docs` and `GET /redoc` of the [HTTP API](http.md#rest) load Swagger UI and ReDoc from the
CDN `cdn.jsdelivr.net`, so those pages need the internet. `GET /openapi.json` does not. `report.html` and `index.html`
of [perf](perf-output.md#layout) work offline.

## Stability { #stability }

mixtape is pre-alpha: [its first page](index.md) says that the API is likely to change between
releases. The [Changelog](changelog.md) follows Keep a Changelog and says that the project
adheres to Semantic Versioning, and it has what changed in each release. While it is
pre-alpha, pin the version you use.

The project makes these promises, and no others:

| What | Promise | Stated in |
|---|---|---|
| The JSON of `mixtape inspect --json` and of `GET /api/model` | from 0.8, fields are only added, never renamed or removed | [As JSON](cli.md#as-json) |
| The JSON of `mixtape perf compare --json` and `compare.json` | from 0.8, keys are only added, never renamed or removed | [Compare two runs](cli.md#compare-two-runs) |
| `summary.json` and `index.json` | `format_version` changes only when a field is renamed or removed, never when one is added; a document without it is version 1 | [Versions](perf-output.md#format-version) |
| The `code` of an error | a stable name to match on, the same in `--json` errors, HTTP error bodies and WebSocket replies; the `message` is for a person | [Error codes](cli.md#error-codes) |
| The names and units of the perf metrics | fixed | [The numbers](perf.md#the-numbers) |

Nothing else is promised. The docs make no promise about the Python API, the HTTP routes, the
messages of the WebSocket and `--events jsonl`, the exit statuses, the list of error codes, the
text of messages, the control page, or the layout of `samples.jsonl`, `windows.jsonl`, the CSV
files and the HTML reports.
