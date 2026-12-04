# Troubleshooting

Each heading is the text of an error. Find yours, and the fix is under it.

## ModuleNotFoundError: No module named 'gi' { #no-module-named-gi }

The Python that runs your program has no PyGObject: it comes from your system, and a venv does
not see it unless you ask. On macOS, the `gst` extra brings it from PyPI instead.

Make the venv from a Python that has it, with `--system-site-packages`. This command must
succeed with the Python you start from, and print nothing:

```console
$ python3 -c 'import gi; gi.require_version("Gst", "1.0"); \
    from gi.repository import Gst; Gst.IteratorError'
```

Homebrew's Python is `$(brew --prefix)/bin/python3` and Ubuntu's and Debian's is `/usr/bin/python3`. Then
`uv venv --system-site-packages --python` with that Python, or
`python3 -m venv --system-site-packages .venv`. With the system's packages, `uv tool install` and
`uvx` cannot do this: their venvs do not see them. [Install](index.md#install) has the steps.

On macOS without Homebrew, make the venv with uv's own Python and no `--system-site-packages`,
and install the extra, which brings GStreamer and PyGObject with it:

```console
$ uv venv
$ uv pip install 'mixtape[gst]'
```

## error: mixtape needs PyGObject and GStreamer 1.0, from the system Python or on macOS from mixtape[gst]: see https://shashi.to/mixtape/troubleshooting/ { #mixtape-needs-pygobject }

`mixtape run` and `mixtape inspect` could not import PyGObject, GStreamer or gst-python's
overrides, so they stopped with exit status 1. gst-python is the part that makes GStreamer's
classes usable from Python: Homebrew's `gstreamer` includes it, and on Ubuntu it is
`python3-gst-1.0`. The cause and the fix are those of
[the `gi` error above](#no-module-named-gi): install GStreamer, PyGObject and gst-python on the
system, and make the venv from a Python that has them. On macOS, `mixtape[gst]` installs them
from PyPI instead; the extra installs nothing on Linux, where there are no such wheels.

## termios.error: (19, 'Operation not supported by device') { #gst-inspect-termios }

With `mixtape[gst]`, the venv's `gst-inspect-1.0` and `gst-launch-1.0` are Python wrappers, and
they fail with this error when their input is not a terminal, in a script or a service. With
their input piped the error is `termios.error: (25, 'Inappropriate ioctl for device')`. Use
`mixtape inspect NAME` and `mixtape run`, which do not need one:

```console
$ mixtape inspect x264enc > /dev/null && echo found
found
```

## Failed to load plugin '…/gstreamer_python/lib/gstreamer-1.0/libgstpython.dylib' … Library not loaded: @rpath/libpython3.13.dylib { #libgstpython }

A warning of GStreamer from `mixtape[gst]`, and a harmless one: `libgstpython.dylib` is
GStreamer's loader for plugins written in Python, which mixtape does not use. It appears only
while GStreamer builds its plugin registry, on the first start in a new environment, and the
plugins mixtape uses load all the same.

## GStreamer is building its plugin registry: the first start takes up to a few minutes { #building-registry }

Not an error: with `mixtape[gst]`, GStreamer scans every plugin of the wheels the first time it
starts in an environment, which takes 0.5 to 2 minutes, and mixtape logs this warning before it
does. It keeps the result in a registry of that environment, and later starts take under a
second. A new venv builds its own.

## no element "x264enc" { #no-element-x264enc }

The pipeline needs `x264enc`, which is in gst-plugins-ugly, and this GStreamer does not have that
plugin. `mixtape run` prints it as the last words of an invalid pipeline, after the description, and
`Player.from_description` raises `PlayerDescriptionError` with the same words:
`error: invalid pipeline 'videotestsrc ! x264enc ! fakesink': no element "x264enc"`.

Homebrew's `gstreamer` and `mixtape[gst]` have the plugin. On Ubuntu,
`sudo apt install gstreamer1.0-plugins-ugly`. Check that the element is there (with
`mixtape[gst]`, `mixtape inspect x264enc`: [see above](#gst-inspect-termios)):

```console
$ gst-inspect-1.0 --exists x264enc && echo found
found
```

[Measuring performance](perf.md) records with `x264enc`. Any other element named in this message
is in another plugin: `gst-inspect-1.0 NAME`, run on a machine that has it, says which.

## no element "webrtcsink" { #no-element-webrtcsink }

`webrtcsink` and `webrtcsrc` are in gst-plugins-rs, which Ubuntu does not package. Homebrew's
`gstreamer` and `mixtape[gst]` include it. On Ubuntu, build it with `scripts/build-rs-plugins`
and set `GST_PLUGIN_PATH`: [A WebRTC client](webrtc.md#install) has the commands, and the check
that both elements are there.

## no element "mixtapesink" { #no-element-mixtapesink }

The pipeline has a `mixtapesink`, and this GStreamer cannot find its plugin. `mixtape run` prints
it as the last words of an invalid pipeline and exits 2:
`error: invalid pipeline 'videotestsrc ! mixtapesink': no element "mixtapesink"`.

The element comes from the package `mixtape-sink`, which the `sink` extra installs, and mixtape
finds it with no setting of yours. Install the extra in the venv that runs mixtape, and check
that mixtape finds the element:

```console
$ uv pip install 'mixtape[sink]'
```

```console
$ mixtape inspect mixtapesink > /dev/null && echo found
found
```

Where there is no wheel for your platform, `pip` builds the package with cargo, and its error
says what is missing. [Watch a pipeline in the browser](preview.md#install) has the platforms
and their packages.

`gst-launch-1.0` and `gst-inspect-1.0` are not mixtape and print the same error. For them, set
`GST_PLUGIN_PATH` to the folder of the package, which
`python3 -c 'import mixtape_sink; print(mixtape_sink.plugin_dir())'` prints, or with
`mixtape[gst]` set `GST_PLUGIN_PATH_1_0`: the wheels set that one, and GStreamer then ignores
`GST_PLUGIN_PATH`. [Watch a pipeline in the browser](preview.md#install) has the commands.

## initialised before it could set GST_TRACERS { #gst-tracers }

The message starts `The feature 'perf' needs the tracers …` (or `The feature 'leaks' needs the
leaks tracer …`) and ends `…before anything else initialises GStreamer, or set GST_TRACERS
yourself`. GStreamer [creates its tracers once per process](concepts.md#tracers-once-per-process),
when it initialises, and something in your program initialised it before the feature could ask
for them.

Build the player with `Player.from_description(..., features=['perf'])` before anything else
touches GStreamer, or run `mixtape run --feature perf`, which does. If another library initialises
GStreamer first, set `GST_TRACERS` yourself in the environment.
[First in the process](perf.md#first-in-the-process) shows the program and the full message.

## error: 127.0.0.1:8047 is in use (is another mixtape run --http running?): choose another port with --http PORT { #port-in-use }

Something already listens on that port, often a `mixtape run --http` that is still running. The
command exits 1. Stop the other one, or choose another port. This one stands in for it with a
server on the port; it stops the server on its last line:

```console
$ python3 -m http.server 8047 --bind 127.0.0.1 > /dev/null 2>&1 &
$ until curl -s 127.0.0.1:8047 > /dev/null; do sleep 0.1; done
$ mixtape run --http 8047 "videotestsrc ! fakesink"; echo "exit status $?"; kill $!
error: 127.0.0.1:8047 is in use (is another mixtape run --http running?): choose another port with --http PORT
exit status 1
```

`lsof -i :8047` names the process that holds the port. The [command line](cli.md#the-http-option)
page has the options of `--http`, and the port `0` of [`serve()`](http.md#in-code) asks for a
free one.

## error: cannot reach http://127.0.0.1:8047: [Errno 61] Connection refused: is `mixtape run --http PORT` running there? { #cannot-reach }

`mixtape get`, `set` or `call` found nothing listening at that address, and exited 1, with the
code `connection_failed`. The reason after the URL is the system's: `[Errno 111]` on Linux.
`mixtape watch` words it as the system does: `Connect call failed`.
The player is not running, or it listens on another port or host. Start it with
`mixtape run --http PORT`, and give the client the address it printed (`Serving on …`, or
`{"url": …}` with `--json`). Here the first command finds no server, and the last, once one runs,
works:

```console
$ mixtape get 8047 vol.volume; echo "exit status $?"
$ rm -f /tmp/ready
$ mixtape run --http 8047 --json "audiotestsrc is-live=true ! volume name=vol ! fakesink" > /tmp/ready 2>/dev/null &
$ until [ -s /tmp/ready ] || ! kill -0 $!; do sleep 0.2; done
$ mixtape get 8047 vol.volume; kill -INT $!; wait
error: cannot reach http://127.0.0.1:8047: [Errno 61] Connection refused: is `mixtape run --http PORT` running there?
exit status 1
1.0
```

If the address answers but is not mixtape's, the error is `did not answer as mixtape does`
(`bad_response`): the port belongs to another server. The [client
commands](cli.md#client) have the rest.

## error: unknown key 'run.htp' in ./mixtape.toml: did you mean 'run.http'? { #config-unknown-key }

A config file has a key that mixtape does not know, usually a typo, and the command exited 2, with
the code `config_error`. The hint names the close key. A key can also be right for another
command: `[inspect]` with `http` says `mixtape inspect has no --http`. Fix the key, or run
`mixtape config` to see the file as mixtape reads it. [Config files](config.md#keys) lists the
keys, and [Errors](config.md#errors) shows this one.

## error: invalid value for 'run.http' in ./mixtape.toml: 'abc' is not [HOST:]PORT { #config-invalid-value }

The value of a key is one that its option refuses, or of the wrong TOML type (`it is a string,
not a number`). The message ends with the words of the option's own error, and the key and the
file stand where the flag would. Change the value in the file, or give the flag, which wins over
the file. `mixtape config` finds these errors too, without running anything.

## error: 'run.assistant-key' cannot be set in ./mixtape.toml { #config-cannot-be-set }

A file cannot set `json`, `events`, `verbose`, `config`, `no-config`, or a key with `key`,
`token`, `secret` or `password` in its name, and the hint says what to do instead: pass the
flag, or for an API key set `MIXTAPE_ASSISTANT_KEY` or the provider's own variable in the
environment. [Config files](config.md#keys) has the reason.

## error: no pipeline @tne in ./mixtape.toml: did you mean @tone? { #config-no-pipeline }

`mixtape run @NAME` or `mixtape inspect @NAME` names a pipeline that no config file has, and exits
2 with the code `bad_target`. Check the spelling against the `[pipelines.NAME]` tables, or run
`mixtape config`, which lists the pipelines it found. Without any file, the message is `no
pipeline @tne: no config file was found`: `mixtape config` shows where mixtape looks, and
`--no-config` or `MIXTAPE_NO_CONFIG` turns the files off. [Named pipelines](config.md#pipelines)
has the rest.

## mixtape run exits with status 124 { #timeout-124 }

`mixtape run --timeout SECONDS` stopped the pipeline when the time was up, with an EOS as a first
Ctrl-C does, and exits 124, as `timeout(1)` does. It is not a failure of the pipeline: one that
fails earlier exits 1, and one that ends earlier exits 0. Raise the time, or leave `--timeout`
out. [Stop after a time](cli.md#timeout) has the details.
