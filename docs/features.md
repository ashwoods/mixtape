# Built-in features

The options of the built-in [features](concepts.md#features) and what each adds to the model.
For how to enable them and what they measure, see
[Features](cli.md#features) on the command line page, and
[Measuring performance](perf.md). To write your own, see
[Write a feature](library.md#write-a-feature).

A feature is enabled with `--feature NAME[,KEY=VALUE…]`, or with the `features` argument of a
player. A value is validated against the type of its option: `"0.5"` is a number. An option
that does not exist, or a value that does not fit, is an error with the code `feature_error`
before anything plays ([error codes](cli.md#error-codes)).

| Feature | What it does |
|---|---|
| [`leaks`](#leaks) | counts the GStreamer objects that are alive, by type |
| [`perf`](#perf) | measures the pipeline with tracers, and writes the [output files](perf-output.md) |
| [`tracers`](#tracers) | runs the tracers that `GST_TRACERS` names with the player |
| [`gst:NAME`](#gst-name) | makes any GStreamer tracer a feature |

A feature that needs a tracer has to be [first in the process](concepts.md#tracers-once-per-process).

## Options { #options }

An option that has no default is required.

| Feature | Option | Type | Default | Meaning |
|---|---|---|---|---|
| `leaks` | `interval` | number > 0 | `1.0` | seconds between the checkpoints of the `leaks` tracer |
| `perf` | `out` | path | none | the folder that gets the [output files](perf-output.md); without it nothing is written |
| `perf` | `interval` | number > 0 | `1.0` | seconds per window |
| `tracers` | `names` | string | required | the tracers to run, in the syntax of `GST_TRACERS`: `;` between tracers, parameters in parentheses |
| `tracers` | `log` | boolean | on when `names` has a core tracer, else off | add `GST_TRACER:7` to `GST_DEBUG`: the core tracers write only there |
| `gst:NAME` | the parameters of the tracer | string | the tracer's own | `gst:latency,flags=element` is `latency(flags=element)` in `GST_TRACERS` |

The core tracers, for `log`, are `factories`, `latency`, `leaks`, `rusage` and `stats`.

A feature that is asked for an option it does not have lists the ones it has, with their types.
Here each feature is asked for `nope`:

```console
$ for f in leaks perf tracers; do mixtape inspect --feature "$f,nope=1" "videotestsrc ! fakesink"; done
error: feature 'leaks' has no option 'nope'; its options: interval (number > 0)
error: feature 'perf' has no option 'nope'; its options: out (path), interval (number > 0)
error: feature 'tracers' has no option 'nope'; its options: names (string), log (boolean)
```

## What each adds to the model { #model }

Everything a feature adds is named `feature.name`, and shows up in
[`mixtape inspect`](cli.md#inspect-a-player), the [HTTP API](http.md) and the control page like
the player's own.

| Feature | Kind | Name | Type | What it is |
|---|---|---|---|---|
| `leaks` | property | `leaks.alive` | object | the objects created since tracking started and not yet freed, by type |
| `leaks` | command | `leaks.checkpoint()` | | the change in live objects by type since the last checkpoint |
| `leaks` | command | `leaks.reset()` | | forget the objects counted so far, and go on tracking |
| `perf` | property | `perf.summary` | object | the statistics of the last window, by metric and subject |
| `tracers` | property | `tracers.active` | list of strings | the tracers GStreamer runs in this process |
| `gst:NAME` | properties | `gst:NAME.property` | the tracer's | each readable property of the tracer, read-only, published when the tracer notifies it |
| `gst:NAME` | commands | `gst:NAME.signal(arg1, …)` | the signal's | each action signal of the tracer whose arguments and result the model supports |

`mixtape inspect --feature NAME` prints them, with their descriptions: see the samples under
[leaks](cli.md#leaks), [tracers](cli.md#tracers) and [gst:NAME](cli.md#gstname).

## Needs { #needs }

| Feature | Needs | Refused |
|---|---|---|
| `leaks` | the `leaks` tracer | |
| `perf` | the core tracers `latency` and `stats`. It reads the gst-plugins-rs tracers `queue-levels`, `buffer-lateness` and `pad-push-timings` when they are installed, and leaves their [metrics](perf-output.md#metrics) out, with a warning, when they are not | |
| `tracers` | each tracer `names` lists | |
| `gst:NAME` | the tracer `NAME` | `gst:leaks`, which has its own feature, and the tracers that `perf` reads, beside `perf` |

[Compatibility](compatibility.md#gst-plugins-rs) says what gst-plugins-rs is and where it
comes from.

## leaks { #leaks }

Tracks the live GStreamer objects with the `leaks` tracer. The singletons `GstSystemClock` and
`GstTaskPool` are left out, as they live for the whole process. When the player is torn down, a
warning names what is still alive once the pipeline is in NULL.

## perf { #perf }

Measures with the core `latency` and `stats` tracers and the gst-plugins-rs ones, and with the
CPU time of the process and its threads. Every `interval` seconds the samples make a window,
published as `perf.summary`. With `out` the folder gets the files that
[Perf output files](perf-output.md) describes.

## tracers { #tracers }

Adds the entries of `names` to `GST_TRACERS` before GStreamer is initialised. An entry that the
environment already has for the same tracer keeps its parameters, with a warning, and so does
a `GST_DEBUG` that already has `GST_TRACER`.

## gst:NAME { #gst-name }

`NAME` is the factory name of a tracer: lowercase letters, digits, `-` and `_`. A tracer that
GStreamer does not have is an error. The commands of its action signals are called with
`arg1`, `arg2`… in order, as GObject keeps no names for them.
