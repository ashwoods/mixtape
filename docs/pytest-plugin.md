# The pytest plugin

The options and the marker of the pytest plugin that comes with mixtape, which measures each
test with GStreamer's tracers. For what it does with a suite, a budget that fails and a
baseline, see [The recorder as a test suite](perf.md#the-recorder-as-a-test-suite).

The plugin is registered by the `pytest11` entry point `mixtape`, so installing mixtape is all
it takes. Without `--mixtape-perf` it does nothing and imports no GStreamer.

## Options { #options }

The plugin's options are in the `measure tests with GStreamer's tracers` group of
`pytest --help`.

| Option | Value | Default | Meaning |
|---|---|---|---|
| `--mixtape-perf` | `DIR` | off | measure each test, and write the [session](perf-output.md#layout) to `DIR`: a folder for each test that ran a pipeline, `index.json` and `index.html` |
| `--mixtape-perf-samples` | none | off | also write `samples.jsonl` and a [CSV per metric](perf-output.md#metric-csv) for each test |
| `--mixtape-perf-interval` | `SECONDS` | `1.0` | seconds per window of a running test; a number above 0 |
| `--mixtape-perf-baseline` | `BASE` | off | at the end of the session, compare it with an earlier one, the `DIR` of its `--mixtape-perf`: write `DIR/compare.json`, print the regressions and fail the session on any |

The other three do something only with `--mixtape-perf`: `--mixtape-perf-baseline` without it
is a usage error. So is a baseline that is the same folder as `DIR` or has no `index.json`. The
comparison is that of [`mixtape perf compare`](cli.md#compare-two-runs).

## Usage errors { #usage-errors }

The plugin stops pytest with a usage error, before any test runs, when:

- `--mixtape-perf` runs with `pytest-xdist` workers (`-n` above 0): a session is measured
  serially. Run without `-n`, or with `-n 0`.
- PyGObject or GStreamer is missing.
- something initialised GStreamer before pytest read its options, such as a plugin loaded with
  `-p` or `PYTEST_PLUGINS`: [the tracers](concepts.md#tracers-once-per-process) exist only if
  `Gst.init` creates them.
- a `perf` marker is wrong: see below.

It sets `GST_TRACERS` and `GST_DEBUG_NO_COLOR` for GStreamer's start and gives them back, so the
processes that tests start measure nothing.

## The perf marker { #marker }

`@pytest.mark.perf(metric_stat=limit, …)` fails the test at the end of its call when the worst
subject of a metric is over its limit. It does nothing without `--mixtape-perf`.
`pytest --markers` lists it. `perf(pipeline_latency_p95="20ms", process_cpu_mean="150%")` is
two budgets: each keyword is one.


| Part | Values |
|---|---|
| metric | a [metric](perf-output.md#metrics), its name with `_` for `.`: `pipeline_latency`, `queue_fill` |
| statistic | `n`, `mean`, `p50`, `p95`, `p99` or `max`, after the last `_` |
| limit | a number in the unit of the metric, or a string with a unit, as the table below says |

The unit a string limit takes depends on the unit of the metric:

| Unit of the metric | Metrics | A string limit |
|---|---|---|
| `ns` | the latencies, `pad.interval`, `pad.lateness`, `pad.push`, `queue.time` | `ns`, `us` or `µs`, `ms`, `s`: `"20ms"` |
| `%` | `process.cpu`, `thread.cpu` | `%`: `"150%"` |
| `ratio` | `queue.fill` | `%`: `"90%"` is 0.9 |
| anything else | `pad.buffers`, `pad.bitrate`, `queue.bytes`, `queue.buffers` | none: a number |

A limit on the statistic `n` is a number whatever the metric.

A marker with a positional argument, an unknown metric or statistic, or a limit with a unit its
metric does not take is a usage error, naming the test. When a test has the marker at several
levels (a module, a class, the function), the closest one wins for each keyword, and the
others' keywords still apply. A test that has no samples of a budget's metric fails.

## JUnit properties { #junit }

With `--junitxml`, each measured test has these properties:

| Property | Value |
|---|---|
| `perf.<metric>.p95` | the highest p95 of the metric among its subjects, in the unit of the metric |
| `perf.<metric>.max` | the highest max |
| `perf.budget.<metric>.<statistic>` | the limit of a budget, in the unit of the metric |

The same worst values are in [`index.json`](perf-output.md#index-json).
