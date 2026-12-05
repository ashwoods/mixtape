# Contributing

## Set up

You need [uv] and GStreamer with its Python bindings. The tests of the documentation's examples
also use gst-plugins-bad, gst-plugins-ugly and libnice's GStreamer plugin:

```console
$ brew install uv gstreamer libnice-gstreamer    # macOS (Homebrew)
$ sudo apt install python3-gi python3-gst-1.0 gstreamer1.0-tools \
    gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
    gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly gstreamer1.0-nice    # Debian/Ubuntu
```

Ubuntu does not package the Rust plugins of gst-plugins-rs: the perf tracers (`queue-levels`,
`buffer-lateness`, `pad-push-timings`) and `webrtcsink` and `webrtcsrc`. Homebrew's `gstreamer`
includes them. Without them, the tests that need them skip.

On Debian/Ubuntu, `scripts/build-rs-plugins` builds them, as CI does. It installs nothing, so
you need cargo (Rust 1.92 or newer), git, a C toolchain, pkg-config and the GStreamer
development packages first. The build takes minutes. Then put its folder on `GST_PLUGIN_PATH`:

```console
$ sudo apt install libgstreamer1.0-dev libgstreamer-plugins-base1.0-dev libgstreamer-plugins-bad1.0-dev
$ scripts/build-rs-plugins ~/.cache/gst-rs-plugins
$ export GST_PLUGIN_PATH=~/.cache/gst-rs-plugins
```

[A WebRTC client](docs/webrtc.md#install) has the same steps and a check that the elements are
found.

Rust is optional, and only for `sink/`: `mixtapesink`, a GStreamer plugin that is the separate
package `mixtape-sink`, installed with `pip install "mixtape[sink]"`. It needs cargo (Rust 1.92
or newer with rustfmt and clippy), a C toolchain, pkg-config and the GStreamer development
files (`libgstreamer1.0-dev` and `libgstreamer-plugins-base1.0-dev` on Debian/Ubuntu; Homebrew's
`gstreamer` has them). With cargo on `PATH`, `scripts/check` lints and tests the crate too, and
builds the plugin for the Python tests. Without it, it says so, and the tests that need
`mixtapesink` skip. `scripts/build-sink` builds just the plugin and prints its folder, for
`GST_PLUGIN_PATH`. The dev dependencies do not include `mixtape-sink`, so you can work on
mixtape without Rust.

On macOS, GStreamer and PyGObject can also come from GStreamer's PyPI wheels instead of Homebrew,
with the `gst` extra: see [Run the checks on the wheels](#run-the-checks-on-the-wheels).

## Run the checks

`scripts/check` runs every check: ruff lint, ruff format, mypy, pytest, and the documentation's
commands and build:

```console
$ scripts/check
```

To run a part of it, put group flags before any pytest arguments. `--lint` runs ruff check, ruff
format --check and mypy. `--tests` runs pytest without the documentation's tests
(`tests/test_doc_samples.py` and `tests/test_docs.py`). `--docs` runs only those two: the
documentation's commands and its build. With no flag, all three run; flags combine:

```console
$ scripts/check --lint --docs
```

The remaining arguments go to pytest: `scripts/check -k eos`, or `scripts/check --tests -k eos`.
A `-k` with a path, `-k tests/test_eos.py` or `-k tests/test_eos.py::test_name`, runs that
path, as a test runner's filter means it.

With cargo on `PATH`, `--lint` also runs `cargo fmt --check` and `cargo clippy --all-targets -- -D
warnings` in `sink/`, and `--tests` runs `cargo test`. `--tests` and `--docs` first build the
plugin with `scripts/build-sink` and put its folder first on `GST_PLUGIN_PATH`, so the tests and
the documentation's commands find `mixtapesink`; run together, they share one cargo build, as
cargo locks its target folder. With `MIXTAPE_REQUIRE_ALL=1`, no cargo is an error.
`scripts/sink-wheel-smoke` builds both wheels, installs `mixtape[sink]` into a new venv and
checks that `mixtape inspect mixtapesink` finds the element with no `GST_PLUGIN_PATH`, as CI
does. On macOS it builds the sink as the release does, against the locked wheels of the `gst`
extra (a download of about 320 MB, and uv's Python 3.13), and loads it with Homebrew's GStreamer.

pytest runs on up to 4 xdist workers. For one worker, for example with `--pdb` or `-s`, pass
`-n 0`: `scripts/check --tests -n 0 -s -k eos`. The samples in `perf.md` and
`tests/test_examples_perf.py` always run one after another on one worker (xdist group `perf`),
because the x264 encodes would slow each other down.

The first run creates `.venv` from the Python that has `gi` (Homebrew's `python3`, or
`/usr/bin/python3`; set `MIXTAPE_PYTHON` to choose another) with `--system-site-packages`, so
the venv sees PyGObject and GStreamer's Python overrides, then `uv sync`s the dev dependencies.

After that, `uv run pytest`, `uv run ruff format` and `uv run mypy` work on their own, unless
`UV_PYTHON` or a global `uv python pin` asks for another Python: then uv replaces the venv, and
`scripts/check` guards against that. To switch to another Python, `rm -rf .venv` and run
`scripts/check` again.

`uv run mkdocs serve` serves the documentation at http://127.0.0.1:8000 while you edit it.

### Run the checks on the wheels { #run-the-checks-on-the-wheels }

On macOS, `MIXTAPE_GST=wheels` runs the same checks with GStreamer and PyGObject from the `gst`
extra's PyPI wheels (GStreamer 1.28, PyGObject 3.50), with no Homebrew GStreamer needed:

```console
$ MIXTAPE_GST=wheels scripts/check
```

The venv is uv's own Python, with no system site-packages, and `uv sync --extra gst` fills it: a
`.venv` that sees the system's site-packages is made again, as two GStreamers and two PyGObjects
must not meet.
`MIXTAPE_PYTHON` picks the Python, a path or a version such as `3.13`. With cargo, `sink/` builds
against the wheels, not Homebrew: `scripts/gst-wheels-pkgconfig` writes the pkg-config files
that point at them, and the build goes to `sink/target/wheels`, so a build against Homebrew in
`sink/target` stays as it was. The sink's tests run with a plugin registry of their own, in that
folder.

`scripts/wheel-smoke` and `scripts/sink-wheel-smoke` take the variable too: they install the built
wheel of mixtape, or of mixtape and `mixtape-sink`, as `mixtape[gst]` and `mixtape[sink,gst]`
into a new venv on uv's Python, and run `mixtape inspect` there:

```console
$ MIXTAPE_GST=wheels scripts/wheel-smoke
$ MIXTAPE_GST=wheels scripts/sink-wheel-smoke
```

The first start in a new venv builds GStreamer's plugin registry, which takes a minute or two.

### CI

`ci.yml` runs on every push to `main` and every pull request, in four jobs:

| Job | GStreamer from | What it runs |
|---|---|---|
| `Ubuntu 24.04 (rs)` | apt, and the Rust plugins built with `scripts/build-rs-plugins` | `scripts/check`, `scripts/wheel-smoke`, `scripts/sink-wheel-smoke` |
| `Ubuntu 24.04 (stock)` | apt only, with no cargo | `scripts/check`, `scripts/wheel-smoke` |
| `macOS (Homebrew)` | Homebrew | the same three |
| `macOS (uv wheels)` | the `gst` extra, on uv's Python 3.13 | the same three, with `MIXTAPE_GST=wheels` |

## Tests that may be flaky

Some tests bound a measured time, latency or CPU share, and a busy machine can break the bound
whatever the code does. Such a test is marked `@pytest.mark.flaky(reason=...)` and checks its
bounds with `tests.flaky.timing(ok, message)`, after its other checks. A bound that does not hold
is reported as an xfail, not a failure: `x` in the progress, and a line
`XFAIL ... - flaky, <reason>: <message>` in the summary. On GitHub Actions it is also a warning
annotation. Any other failure of the test still fails, and so does `timing()` in a test without
the marker.

A doc sample sets `flaky=` and `out_of_time=` on its `Sample`. The page's block is still checked
strictly; only the run's timing bounds, a run over its timeout, the program printing its
out-of-time line, or a server printing nothing before its timeout are an xfail. A server's
sample (`hangs=True` and `exact=True`) is flaky even without `flaky=`.

These tests may be flaky:

- The `record-and-read`, `compare`, `suite`, `budget-fails` and `baseline` samples of `perf.md`,
  and `tests/test_examples_perf.py`: the latency and CPU of x264 encodes of a live source depend
  on the load.
- The doc samples that start a server and show what it prints first (`hangs=True` and
  `exact=True`): it has the sample's timeout, 6 or 10 s, to start and say so.
- The `demo` sample of `webrtc.md` and the call tests of `tests/test_examples_webrtc.py`: a call
  has 30 s to get going.
- `tests/test_pytest_plugin.py::test_a_budget_fails_the_test_that_is_over_it`: the budget of
  `test_generous`.
- `tests/test_threads.py`: the CPU of the threads adding up to the process's within 25%.
- `tests/test_failures.py`: the half-second bounds on the loop's answers.
- `tests/test_model.py::test_property_changes_come_from_a_busy_loop_without_stalling_streaming`:
  at most 5% of a live stream's buffers coming over 20 ms late while the loop is busy.
- `tests/test_gst_c_crash.py`: the hang ending within 10 s.

A new test may use the mechanism only for a bound on what the machine's speed decides, never for
the shape of an output or for behaviour. When a run shows an XFAIL `flaky` line and the machine
is not busy, look at it: the bound may have broken because of the code.

## Without a native GStreamer

Run the same checks in Docker (Ubuntu 24.04), with the same arguments as `scripts/check`:

```console
$ scripts/check-linux
$ scripts/check-linux --tests -k eos
```

It builds one image, `mixtape-check`, runs it with `--rm`, and then removes the images that a
rebuild left dangling. It warns when the disk has less than 10 GB free. The image installs the
dependencies in a layer of its own, rebuilt only when `uv.lock` changes, and runs the checks as
your user, so what they write into the checkout is yours.

The image has only Ubuntu's own GStreamer packages, without the Rust plugins and without cargo,
so the tests that need them, and the sink's, skip there. CI's `rs` job, which builds them, and
its two macOS jobs run everything.

## gst-c-crash

`tests/test_gst_c_crash.py` runs `mixtape run` against the failing elements of
[gst-c-crash](https://github.com/ashwoods/gst-c-crash) and skips unless they are found. Build it
and run:

```console
$ GST_PLUGIN_PATH=<build>/gst scripts/check
```

Several folders join with `:`, for example the Rust plugins and gst-c-crash:
`GST_PLUGIN_PATH=~/.cache/gst-rs-plugins:<build>/gst`.

## Documentation

Every command and program in `docs/` and the README runs in the test suite: see
`tests/doc_samples.py` for the rules, and `tests/samples/` for the sample of each page.

A sample that needs a tool or a GStreamer element the machine lacks skips. With
`MIXTAPE_REQUIRE_ALL=1` it fails instead; CI sets it in the jobs that install everything (`rs`
and the two macOS jobs, with Rust for the sink), so they cannot pass by skipping. A sample for
another platform still skips.

### Screenshots

The pictures of the control page in `docs/images/` come from `scripts/screenshots`: it runs each
example with `mixtape run --http`, drives headless Chrome over the DevTools protocol and saves
the PNGs in the light theme. Its shots are `control-page`, `graph-edit`, `ended`, `perf-live`,
`assistant`, `element-props`, `commands-unavailable`, `notice-error`, `assistant-answer`,
`studio-preview`, `preview-strip`, `preview-branch`, `preview-audio` and `live-branch`. Run it
after a change to the page, and commit the images:

```console
$ uv run scripts/screenshots              # all fourteen, about a minute
$ uv run scripts/screenshots ended        # or only the ones you name
```

It needs Google Chrome or Chromium (set `CHROME` to its path when the script does not find it),
the `http` and `assistant` extras (`uv sync` installs them), and, for `perf-live`, `x264enc` and
the `gst-plugins-rs` tracers ([Perf](docs/perf.md) says where they come from). Besides:

- The Preview shots (`studio-preview`, `preview-strip`, `preview-branch`, `preview-audio` and
  `live-branch`) build `mixtapesink` with `scripts/build-sink`, so they need cargo and the
  GStreamer development files, as [Set up](#set-up) says.
- `assistant` uses pydantic-ai's test model and `assistant-answer` a scripted one, in
  `scripts/screenshot_assistant.py`: neither needs an API key.
- ImageMagick's `magick`, if it is installed, shrinks each PNG to 256 colours.

## .ultimate

`.ultimate/` configures [Ultimate](https://github.com/HazAT/ultimate), the coding agent the
maintainer works with: the checks a branch must pass before it lands on `main` (the ones above)
and a skill for following CI. You don't need it to contribute.

## Releasing

For the maintainer. Release only when you decide to. The steps, as 0.7.0 and 0.8.0 went:

1. Set `version` in `pyproject.toml` from the dev version (`0.8.1.dev0`) to the release version,
   for example `0.9.0`. Set the same version in `sink/pyproject.toml` and in the pin of the
   `sink` extra (`mixtape-sink==0.9.0`), then run `uv lock`, which sets them in `uv.lock` too.
   `release.yml` fails unless the tag is that version, and the sink's and the pin too. When
   `examples/heartbeat_plugin` uses an API that is new in the release (0.9.0: `Feature.spawn`),
   raise its `mixtape` dependency in its `pyproject.toml` to the release, `mixtape>=0.9`.
2. In `Changelog.md`, replace the heading `## X.Y.Z (unreleased)` with the release and its date,
   as in `## 0.8.0 (2026-11-17)`.
3. Land both on `main`, push, and wait for CI to pass on that commit. `scripts/ci-status`
   prints one line per job of its CI and docs runs, and exits 0 when every job passed, 1 when
   one failed, 4 when a job never got a runner (marked ↻; run it again with the command its
   line shows, `gh run rerun <run> --failed`) and 8 while one is still running. `--wait` asks
   again every 30 seconds until no job is running:

   ```console
   $ scripts/ci-status --wait <sha>
   ```

4. Tag that commit, with no `v` (`0.7.0`, `0.8.0`), and push the tag:

   ```console
   $ git tag -a 0.9.0 -m "mixtape 0.9.0" <sha> && git push origin 0.9.0
   ```

5. Create the GitHub release from the Changelog section: the awk line writes the lines between
   the release's heading and the previous release's.

   ```console
   $ awk '/^## 0.9.0/{f=1;next} /^## 0.8.0/{f=0} f' Changelog.md > notes.md
   $ gh release create 0.9.0 --title "0.9.0" --notes-file notes.md --verify-tag
   ```

6. Publishing the release runs `release.yml`, with three jobs in a row:
   - `ci` calls `ci.yml` on the tag: the release goes no further unless every check passes.
   - `dist` checks that `uv version --short` is the tag, builds the wheel and the sdist with
     `uv build`, attests their provenance, and attaches them to the release.
   - `pypi` uploads them to PyPI by trusted publishing, in the GitHub environment `pypi`. On
     pypi.org the project's publisher is owner `ashwoods`, repository `mixtape`, workflow
     `release.yml`, environment `pypi`. No token is stored.

   `mixtape-sink` has three more jobs. The first needs `ci` too, so it runs beside `dist`:
   - `sink-build` checks that `sink/pyproject.toml` and the extra's pin are the tag, and builds
     the wheels: macOS arm64 (`macos-15`, built against the wheels of the `gst` extra from
     `uv.lock`, so it links GStreamer by `@rpath` and loads Homebrew's too), Linux x86_64 and
     Linux aarch64 (Ubuntu 24.04, run through `auditwheel repair` to `manylinux_2_39`, without
     GStreamer's and GLib's libraries, which the user installs), and the sdist.
   - `sink-dist` attests the files and attaches them to the release.
   - `sink-pypi` uploads them to PyPI after `pypi`, in a job of its own: mixtape is published
     whether or not the sink's upload works. Once only, before the first release with the
     sink, add a pending publisher for `mixtape-sink` on pypi.org (Your account, Publishing):
     the same as mixtape's, owner `ashwoods`, repository `mixtape`, workflow `release.yml`,
     environment `pypi`.
7. When `release.yml` has succeeded, `docs.yml` deploys the site, https://shashi.to/mixtape/,
   from the released commit (a `workflow_run` of Release), so the site never names a version
   PyPI does not have. To deploy by hand, run the docs workflow from the Actions tab
   (`workflow_dispatch`).
8. Check the release:
   - `gh attestation verify <file> --repo ashwoods/mixtape` on a wheel or sdist downloaded from
     the GitHub release;
   - pypi.org/project/mixtape and pypi.org/project/mixtape-sink list the version;
   - the site's Changelog page has the release's heading (the Overview's version is a PyPI
     badge, which shows it whether or not the site was deployed).
9. Back on `main`, set `version` to the next dev version (for example `0.9.1.dev0`, also in
   `sink/pyproject.toml` and the extra's pin, then `uv lock`) and add a `## 0.9.1 (unreleased)`
   section at the top of `Changelog.md`, as `0.8.1.dev0` followed `0.8.0`.

[uv]: https://docs.astral.sh/uv/
