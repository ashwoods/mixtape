# Watch a pipeline in the browser

`mixtapesink` is a GStreamer element that you put at the end of a branch. With
`mixtape run --http`, the control page shows what reaches it, live, with its sound. It encodes
H.264 (or JPEG) and Opus only while someone watches, and it waits for the pipeline's clock, so a
file plays in real time.

This is a how-to. It assumes that [mixtape runs](index.md#install) and that you have a
[control page](http.md#the-control-page).

## Install { #install }

The element is written in Rust and is the separate package `mixtape-sink`. The `sink` extra
installs it next to mixtape, with the `http` extra for the page:

=== "macOS"

    ```console
    $ brew install gstreamer
    $ uv pip install 'mixtape[http,sink]'
    ```

    The package has a wheel for Apple silicon, built against Homebrew's GStreamer. Encoding uses
    VideoToolbox.

=== "Ubuntu"

    ```console
    $ sudo apt install gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly
    $ uv pip install 'mixtape[http,sink]'
    ```

    The package has wheels for x86_64 and aarch64 on glibc 2.39 or newer, which is Ubuntu 24.04.
    H.264 needs an encoder, `x264enc` from gst-plugins-ugly, and `h264parse`, from
    gst-plugins-bad. Run these after the packages and the venv of [Install](index.md#install).

On any other platform, `pip` builds the package from its source, with cargo and the GStreamer
development files: the steps are those of the
[contributing guide](https://github.com/ashwoods/mixtape/blob/main/CONTRIBUTING.md#set-up).

!!! note "Not on PyPI yet"
    Until a release publishes `mixtape-sink`, install it from a source checkout, as the
    [contributing guide](https://github.com/ashwoods/mixtape/blob/main/CONTRIBUTING.md#set-up)
    says.

mixtape finds the element with no setting of yours. Check that it does:

```console
$ mixtape inspect mixtapesink > /dev/null && echo found
found
```

If it prints `no element "mixtapesink"` instead, see
[Troubleshooting](troubleshooting.md#no-element-mixtapesink). Only `gst-launch-1.0` and
`gst-inspect-1.0`, which are not mixtape, need `GST_PLUGIN_PATH` to find it:

```console
$ export GST_PLUGIN_PATH="$(python3 -c 'import mixtape_sink; print(mixtape_sink.plugin_dir())')"
```

## A first run { #first-run }

`mixtapesink` has two request pads, `video` and `audio`, at most one of each. A source of video
and one of audio, linked to them by name:

```console
$ mixtape run --http 8047 "mixtapesink name=s  videotestsrc ! s.video  audiotestsrc ! s.audio"
Serving on http://127.0.0.1:8047
```

Open that address. Under the pipeline's graph there is a Preview strip, with a tile for `s`
that plays its video, and its sound behind an unmute control: a browser does not play sound
until you ask for it. Neither source is live, and they still play in real time, as the sink
waits for the pipeline's clock.

Nothing is encoded while no tile watches. The element says how many do, in its read-only
property `viewers`:

```console
$ mixtape run --http 8047 "mixtapesink name=s  videotestsrc ! s.video" 2>/dev/null &
$ until curl -sf 127.0.0.1:8047/api/model > /dev/null; do sleep 0.2; done
$ curl -s 127.0.0.1:8047/api/elements/s | grep -o '"viewers":[0-9]*'; kill -INT $!
"viewers":0
```

The other property, `encoder`, is the H.264 encoder that the element found: the first installed
of `vtenc_h264_hw`, `vtenc_h264`, `x264enc` and `openh264enc`. It is empty when there is none,
and a viewer can still ask for JPEG.

## Several sinks { #several-sinks }

Each `mixtapesink` is a stream of its own, with a tile for it. A `tee` sends one source to two
of them, here at two sizes. Each branch of a `tee` needs its `queue`, as in any pipeline:

```console
$ mixtape run --http 8047 "videotestsrc is-live=true ! tee name=t \
    t. ! queue ! videoscale ! video/x-raw,width=640,height=360 ! mixtapesink name=big \
    t. ! queue ! videoscale ! video/x-raw,width=160,height=90 ! mixtapesink name=small"
Serving on http://127.0.0.1:8047
```

Neither sink has an `audio` pad, so their tiles have no sound. Give each sink a `name`: it is
in the address of its stream.

## Without `--http` { #without-http }

Nothing can watch a `mixtapesink` without the page, so `mixtape run` says so, once, and plays
on: the stream is dropped.

```console
$ mixtape run "videotestsrc num-buffers=30 ! mixtapesink"
warning: mixtapesink 'mixtapesink0' has no viewer without --http: its stream is dropped
```

With several sinks the one warning lists them all.

## Read the stream from your own program { #read-the-stream }

The page reads the stream of a sink from the WebSocket `/api/streams/{element}`, and so can a
program: [Streams](http.md#streams) has its options and its messages. This one serves a player
in its own loop, as [In code](http.md#in-code) shows, connects to its sink `s` asking for JPEG
and no audio, prints the config that the stream starts with, and counts ten frames. It needs the
`http` extra, which brings `websockets`:

```python
--8<-- "examples/preview_client.py:client"
```

A client of another program connects to the address that `mixtape run --http` prints, with
`ws://` for `http://`. It passes the same `Host` and `Origin` checks as the other routes
([Security](http.md#security)): a program sends no `Origin`, and a page of another site does.

## What to know { #caveats }

### The page needs a secure context for H.264 and sound { #secure-context }

The page decodes with WebCodecs, the browser's decoder API, which only a secure context may use:
`https`, or `localhost`. Over plain `http` at the address of a machine on your network, the page
falls back to JPEG, with no audio. Opened at `localhost`, it works fully, and so does an SSH
tunnel to a server, which makes the page `localhost` for the browser:

```console
$ ssh -L 8047:127.0.0.1:8047 box.example
```

Then open `http://127.0.0.1:8047` on your machine, while `mixtape run --http 8047` runs on
`box.example`.

### No authentication { #no-authentication }

!!! warning "Whoever reaches the port sees and hears the stream"
    The server binds to `127.0.0.1` unless you say otherwise, and checks only that a request's
    `Host` and `Origin` are expected: [Security](http.md#security) says what that keeps out, and
    that it is not authentication. Put a `mixtapesink` on `--http 0.0.0.0:PORT` only on a
    network that you trust.

### The H.264 encoder is not mixtape's { #encoder-licence }

mixtape uses the H.264 encoder that is installed and ships none. `x264enc` is GPL-licensed,
from gst-plugins-ugly, which your system provides. On macOS the element tries VideoToolbox
before it looks for another. JPEG needs no H.264 encoder.
