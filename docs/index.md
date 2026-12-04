# mixtape

[![PyPI version][pypi-badge]][pypi] [![Python versions][python-badge]][pypi] [![CI][ci-badge]][ci] [![License][license-badge]][license] [![Docs][docs-badge]][docs]

mixtape is a Python GStreamer application framework. It sits between `gst-launch-1.0` and a
full application: run a pipeline from the command line and get a control page, a REST and
WebSocket API and live metrics for it, or subclass its asyncio `Player` to build an
application of your own and get the same for free.

!!! warning "Pre-alpha"
    The API is likely to change between releases.

## Why mixtape

- **Over `gst-launch-1.0`.** `gst-launch-1.0` runs a description, and that is all: you cannot
  change a property or call a command while it plays, it has no model of what the pipeline
  exposes, no metrics and nothing to test with. `mixtape run` plays the same description and
  adds `--set`, a control page, a REST and WebSocket API and live metrics.
- **Over raw gst-python.** gst-python can do everything mixtape does. mixtape adds an asyncio
  `Player`: the bus as events, pipeline errors as exceptions, `await player.play()` that
  returns when the state is reached, and a typed model of properties and commands that the
  command line, the API and the control page all read.
- **Over RidgeRun's gstd.** gstd is a daemon that controls many pipelines over TCP or HTTP.
  mixtape has a typed model with JSON Schema, a control page generated from it and a Python
  application framework. It has no daemon for many pipelines, no authentication and no C
  client libraries.
- **Over tracer analysis.** GstShark and `gst-stats` analyse the logs of a run, after it.
  mixtape's `perf` reads GStreamer's tracers while the pipeline plays, draws them on the
  control page and writes a report.
- **Budgets and baselines in pytest.** The one to try first: `@pytest.mark.perf(...)` fails a
  test whose pipeline latency or CPU is over a limit, and `--mixtape-perf-baseline` fails a
  session that got slower than an earlier one ([Measuring performance](perf.md#the-recorder-as-a-test-suite)).

It is not for Windows (it reads the bus through a file descriptor and handles Unix signals),
for serving many pipelines or authenticating clients on a network, or for a production daemon.

## Install

mixtape needs Python 3.12 or newer, GStreamer 1.24 or newer and PyGObject (`gi`). The last two
come from your system, and so does the Python: a system Python of 3.12 or newer means Ubuntu
24.04 or newer, or Debian 13 or newer on Linux. On macOS there is a second way, the `gst` extra,
which installs them from GStreamer's PyPI wheels: [macOS without
Homebrew](#macos-without-homebrew). [Compatibility](compatibility.md) has what CI tests, what
needs gst-plugins-rs and what the project promises not to change.

=== "macOS"

    ```console
    $ brew install gstreamer
    ```

=== "Ubuntu"

    ```console
    $ sudo apt install python3-gi python3-gst-1.0 python3-venv gstreamer1.0-tools \
        gstreamer1.0-plugins-base gstreamer1.0-plugins-good
    ```

Make a venv with [uv](https://docs.astral.sh/uv/) from a Python that has the GStreamer bindings.
This command must succeed, and print nothing, with the Python you start from (Homebrew's is
`$(brew --prefix)/bin/python3`, Ubuntu's and Debian's is `/usr/bin/python3`):

```console
$ python3 -c 'import gi; gi.require_version("Gst", "1.0"); \
    from gi.repository import Gst; Gst.IteratorError'
```

If it prints `ModuleNotFoundError: No module named 'gi'`, see
[Troubleshooting](troubleshooting.md#no-module-named-gi). Then `--system-site-packages` lets the
venv see the bindings, and the `http` extra adds the control page. With the system's GStreamer,
`uv tool install` and `uvx` cannot run mixtape: their venvs do not see the system's packages.

### From PyPI

=== "macOS"

    ```console
    $ uv venv --system-site-packages --python "$(brew --prefix)/bin/python3"
    $ . .venv/bin/activate
    $ uv pip install 'mixtape[http]'
    ```

=== "Ubuntu"

    ```console
    $ uv venv --system-site-packages --python /usr/bin/python3
    $ . .venv/bin/activate
    $ uv pip install 'mixtape[http]'
    ```

With pip instead, from the Python that has the bindings:

```console
$ python3 -m venv --system-site-packages .venv && . .venv/bin/activate && pip install 'mixtape[http]'
```

### macOS without Homebrew

The `gst` extra installs GStreamer, PyGObject and gst-python from GStreamer's own wheels on PyPI,
with the plugins mixtape uses, so uv is all you need, and `uv tool install` and `uvx` work. It is
new: Homebrew above stays the first way, and CI tests both. What it costs:

- About 320 MB to download and about 1 GB installed, for each environment.
- The first start in a new environment takes 0.5 to 2 minutes while GStreamer builds its plugin
  registry, and mixtape logs a warning: `GStreamer is building its plugin registry: the first
  start takes up to a few minutes`. Later starts take under a second.
- The extra includes the x264 encoder, which is GPL and encumbered by patents (the wheels'
  `gpl-restricted` part).
- There are no Linux wheels: Linux stays on apt. Windows is not supported.

Install mixtape as a tool, or run it once with `uvx`:

```console
$ uv tool install 'mixtape[http,gst]'
```

```console
$ uvx --from 'mixtape[gst]' mixtape run "videotestsrc num-buffers=30 ! x264enc ! fakesink"
```

In a project, make the venv with uv's own Python, with no `--system-site-packages`:

```console
$ uv venv
$ . .venv/bin/activate
$ uv pip install 'mixtape[http,gst]'
```

In a uv project, `uv add 'mixtape[gst]'` does the same. Never make this venv with
`--system-site-packages` from Homebrew's Python: it would see two GStreamers and two PyGObjects.
For `mixtapesink`, install `mixtape[sink,gst]`:
[Watch a pipeline in the browser](preview.md#install) has it. [Compatibility](compatibility.md#versions) has the versions the wheels bring, and
[Troubleshooting](troubleshooting.md#gst-inspect-termios) the messages they print that look like
errors.

### From a source checkout

These pages describe the latest release, and each snippet's source link points at its commit;
`main` can be ahead of it. The programs on these pages are in the repository's `examples/`
folder, and they and the commands next to them run from the folder of a checkout, so install
from one to run them:

```console
$ git clone https://github.com/ashwoods/mixtape
$ cd mixtape
```

Then make the venv in it as [above](#from-pypi), and install the checkout instead of the release:

```console
$ uv pip install -e '.[http]'
```

## A first pipeline

`mixtape run` plays a `gst-launch-1.0` description until it ends, and exits 0:

```console
$ mixtape run "videotestsrc num-buffers=60 ! fakesink" && echo done
done
```

A description that GStreamer cannot parse never starts, and exits 2:

```console
$ mixtape run "videotestsrc ! nosuchelement"; echo "exit status $?"
error: invalid pipeline 'videotestsrc ! nosuchelement': no element "nosuchelement"
exit status 2
```

With `--http`, the same player is served until you press Ctrl-C. This one opens a video window,
so the page does not run it:

```console
$ mixtape run --http 8047 "videotestsrc is-live=true ! autovideosink"
Serving on http://127.0.0.1:8047
```

Open that address for a control page, generated from the pipeline, its properties and its
commands ([HTTP API](http.md#the-control-page)). This is the page of `examples/studio.py`, a
`Player` subclass with a test card, a tone and two commands:

![The control page of the Studio player: the graph of its pipeline, the sections of its elements, its commands show and mirror and its properties gain and pattern](images/control-page.png)

The same pipeline in Python: a `Player` drives it from an asyncio loop, and every message on
its bus is also an event:

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 20, "rankSpacing": 24, "subGraphTitleMargin": {"top": 4, "bottom": 12}}}}%%
flowchart LR
  %% hello
  p0n0["videotestsrc"]
  p0n1["fakesink"]
  p0n0 --> p0n1
```

```python
--8<-- "examples/hello.py:main"
```

The `# >` comments are what the program prints, and the tests check that it still does. Every
program on these pages is in [`examples/`](https://github.com/ashwoods/mixtape/tree/main/examples)
and runs from a checkout, here with `python3 examples/hello.py`.

## Where to go next

- [Concepts](concepts.md): what a player, its model, its threads, its features and its
  interfaces are, and why some features have to come first in the process.
- [Command line](cli.md): `mixtape run` and `mixtape inspect`, setting properties, the control
  page with `--http`, and features with `--feature`.
- [Writing an application](library.md): subclass `Player`, declare properties and commands,
  react to events, and write a feature of your own.
- [Changing the pipeline live](live-changes.md): put elements in and take them out while it
  plays, and undo and redo the changes.
- [HTTP API](http.md): the REST and WebSocket API behind the control page.
- [Watch in the browser](preview.md): see and hear a pipeline's video and audio on the control
  page, with `mixtapesink`.
- [Measuring performance](perf.md): a real-world recorder measured with GStreamer's own tracers,
  its report, and budgets and baselines in a pytest suite.
- [A WebRTC client](webrtc.md): an application that calls another over WebRTC.
- [Two pipelines](two-pipelines.md): pipelines that feed each other, in one process or two.
- [Changelog](changelog.md): what changed in each release.

Every command and every snippet on these pages runs in mixtape's test suite, except the installs
and the commands that need a camera, a window or a server of yours, which the page says. Each
snippet links to its source and the tests that cover it. Something broke? See
[Troubleshooting](troubleshooting.md).

[pypi]: https://pypi.org/project/mixtape/
[pypi-badge]: https://img.shields.io/pypi/v/mixtape.svg
[python-badge]: https://img.shields.io/pypi/pyversions/mixtape.svg
[ci]: https://github.com/ashwoods/mixtape/actions/workflows/ci.yml
[ci-badge]: https://github.com/ashwoods/mixtape/actions/workflows/ci.yml/badge.svg?branch=main
[license]: https://github.com/ashwoods/mixtape/blob/main/LICENSE
[license-badge]: https://img.shields.io/pypi/l/mixtape.svg
[docs]: https://shashi.to/mixtape/
[docs-badge]: https://img.shields.io/website?url=https%3A%2F%2Fshashi.to%2Fmixtape%2F&label=docs
