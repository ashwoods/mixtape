# Perf output files

The files that the [`perf` feature](features.md#perf) and `pytest --mixtape-perf` write, and
the fields in them. For how to read them, see [Measuring performance](perf.md#record-it).

Times are integers in nanoseconds on the clock of the tracers: zero is when GStreamer
initialised. A value is in the unit of its [metric](#metrics).

## Where the files are { #layout }

`mixtape run --feature perf,out=DIR` writes a run to `DIR`. `pytest --mixtape-perf DIR` writes a
session: one folder per test that measured more than the CPU, with the files of a run, and the
files of the session beside them. A test that ran no pipeline has no folder.

| Path | Written | Format | What it has |
|---|---|---|---|
| `DIR/summary.json` | at the end of a run | JSON | [the statistics of the whole run](#summary-json) |
| `DIR/windows.jsonl` | a line when each window closes | JSON lines | [the statistics of each window](#windows-jsonl) |
| `DIR/samples.jsonl` | as each sample arrives | JSON lines | [every sample](#samples-jsonl) |
| `DIR/<metric>.csv` | as each sample arrives | CSV | [the samples of one metric](#metric-csv) |
| `DIR/report.html` | at the end of a run | HTML | the report, on one page that works offline |
| `DIR/index.json` | at the end of a session | JSON | [every test's outcome and worst numbers](#index-json) |
| `DIR/index.html` | at the end of a session | HTML | `index.json` as a page that links to the reports |
| `DIR/compare.json` | at the end of a session with `--mixtape-perf-baseline` | JSON | the comparison with the baseline, as [`mixtape perf compare --json`](cli.md#compare-two-runs) prints it |

A run is written to `DIR`. In a session, the folder of a test is `DIR/<folder>/`, where
`folder` is the field of its entry in `index.json`: the test's id made readable: `::`
becomes `__`, `/` becomes `.` and other unusual characters become `_`. A name longer than 120
characters is cut to 100 and ends with `-` and 10 hex digits of a hash of the id; a name that
another test's folder already has (ignoring case) gets `-2`, `-3`… added.

`samples.jsonl` and the CSV files are written by `perf,out=DIR` always, and by the pytest
plugin only with [`--mixtape-perf-samples`](pytest-plugin.md#options). Writing a run first
removes the files an earlier run left in its folder.

## samples.jsonl { #samples-jsonl }

One JSON object per line:

| Field | Type | Meaning |
|---|---|---|
| `t_ns` | integer | when the sample was taken |
| `metric` | string | a [metric](#metrics) |
| `subject` | string | what was measured: an element, a pad, a thread |
| `value` | number | in the unit of the metric |

## `<metric>.csv` { #metric-csv }

One file for each metric the run has, named after it (`queue.fill.csv`). The first line is the
header `t_ns,subject,value`, with the same fields as `samples.jsonl` apart from `metric`.

## windows.jsonl { #windows-jsonl }

One JSON object per window, as [`perf.summary`](features.md#model) publishes it:

| Field | Type | Meaning |
|---|---|---|
| `start` | integer | the start of the window |
| `end` | integer | its end, which is the start of the next |
| `metrics` | object | for each metric, for each subject, the statistics below |

| Statistic | Meaning |
|---|---|
| `n` | the number of samples in the window |
| `mean` | their mean |
| `p50` | their median |
| `p95` | their 95th percentile |
| `max` | the highest |
| `last` | the latest |

A metric that is a rate (`process.cpu`, `thread.cpu`, `pad.buffers`, `pad.bitrate`) has one
sample per window.

## summary.json { #summary-json }

The statistics of the whole run, one JSON object:

| Field | Type | Meaning |
|---|---|---|
| `format_version` | integer | `1`: see [Versions](#format-version) |
| `tracers` | list of strings | the `GST_TRACERS` entries of the tracers it read |
| `start_ns` | integer | when the run started |
| `end_ns` | integer | when it ended |
| `lost` | integer | the times the debug log dropped lines before `perf` read them: when it is not 0, some tracer records are missing from the numbers |
| `pipeline` | string | the description of the pipeline, or the id of the test |
| `test` | string | the id of the test: only in a session |
| `interval` | number | seconds per window |
| `graph` | object or null | the pipeline's graph as `GET /api/graph` returns it, for the report: only in a run |
| `windows` | integer | how many windows the run had |
| `metrics` | object | for each [metric](#metrics) it has samples of: `unit`, `description` and `subjects` |

`subjects` maps each subject to these statistics over the whole run:

| Statistic | Meaning |
|---|---|
| `n` | the number of samples |
| `mean` | their mean |
| `p50` | their median |
| `p95` | their 95th percentile |
| `p99` | their 99th percentile |
| `max` | the highest |

## index.json { #index-json }

The session of `pytest --mixtape-perf`, one JSON object:

| Field | Type | Meaning |
|---|---|---|
| `format_version` | integer | `1`: see [Versions](#format-version) |
| `interval` | number | seconds per window |
| `samples` | boolean | whether the tests wrote their samples |
| `tests` | list of objects | one entry per test, in the order they ran |

An entry of `tests`:

| Field | Type | Meaning |
|---|---|---|
| `id` | string | the test's node id |
| `outcome` | string | `passed`, `failed`, `error`, `skipped`, `xfailed`, `xpassed` or `interrupted` |
| `duration` | number | seconds, with setup and teardown |
| `folder` | string or null | the test's folder in `DIR`, null when it ran no pipeline |
| `lost` | integer | as in `summary.json` |
| `metrics` | object | for each metric the test has: its `unit`, and `p95`, `max` and `mean`, each `{"value", "subject"}`: the highest of that statistic among the subjects, and the subject that had it |

The same values go to the JUnit properties of each test, as `perf.<metric>.p95` and
`perf.<metric>.max`, and its budgets as `perf.budget.<metric>.<statistic>`.

## Versions { #format-version }

`summary.json` and `index.json` have a `format_version`, `1` today. A reader takes a document
without one as 1. It changes when a field is renamed or removed, not when one is added.
`mixtape perf compare` refuses a folder with a newer one, with exit status 2.
`samples.jsonl`, `windows.jsonl` and the CSV files have none. What the project promises about
these files is on [Compatibility](compatibility.md#stability).

## Metrics { #metrics }

The names and units of the metrics are fixed. A subject is what the metric is about.
`perf compare` looks at the p95 and the max of the compared metrics: a higher value is worse.

| Metric | Unit | Subject | Source | Compared |
|---|---|---|---|---|
| `element.latency` | `ns` | an element | core `latency` | yes |
| `pipeline.latency` | `ns` | `source→sink`, the names of the two elements | core `latency` | yes |
| `pad.buffers` | `buffers/s` | `element:pad` | core `stats` | no |
| `pad.bitrate` | `bit/s` | `element:pad` | core `stats` | no |
| `pad.interval` | `ns` | `element:pad` | core `stats` | no |
| `pad.lateness` | `ns` | `element:pad` | `buffer-lateness` | no |
| `pad.push` | `ns` | `element:pad` | `pad-push-timings` | no |
| `queue.bytes` | `bytes` | a queue | `queue-levels` | yes |
| `queue.buffers` | `buffers` | a queue | `queue-levels` | yes |
| `queue.time` | `ns` | a queue | `queue-levels` | yes |
| `queue.fill` | `ratio` | a queue | `queue-levels` | yes |
| `process.cpu` | `%` | `process` | the process's CPU time | yes |
| `thread.cpu` | `%` | a thread: named after its pad (`q:src`), or `other` | the threads' CPU time | yes |

`ratio` is 0 to 1. `%` is CPU time over wall time, where 100 is one core. The
`buffer-lateness`, `pad-push-timings` and `queue-levels` tracers are in gst-plugins-rs: see
[Compatibility](compatibility.md#gst-plugins-rs). What each metric means is in
[The numbers](perf.md#the-numbers), and the `compared` column is why
[a comparison](perf.md#fix-it-and-prove-it) leaves out rates, lateness and push time.
