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

    The package has a wheel for Apple silicon. It links GStreamer by `@rpath`, so one wheel loads
    Homebrew's GStreamer or the one that `mixtape[gst]` installs. Encoding uses VideoToolbox.

    Without Homebrew, add the `gst` extra, which installs GStreamer from its PyPI wheels, in a
    venv that has no `--system-site-packages`
    ([macOS without Homebrew](index.md#macos-without-homebrew) has what that costs):

    ```console
    $ uv venv
    $ . .venv/bin/activate
    $ uv pip install 'mixtape[http,sink,gst]'
    ```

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

With `mixtape[gst]` the variable is `GST_PLUGIN_PATH_1_0`: the wheels set it, and GStreamer then
reads it instead of `GST_PLUGIN_PATH`. They add their own folders to yours:

```console
$ export GST_PLUGIN_PATH_1_0="$(python3 -c 'import mixtape_sink; print(mixtape_sink.plugin_dir())')"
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
or when the sink has no `video` pad, and a viewer can still ask for JPEG.

`mixtape inspect` lists both properties with the others of a named element, and `gst-inspect-1.0`
says which pads the element has, and which caps they take:

```console
$ mixtape inspect "mixtapesink name=s" | sed -n '/^s /,$p'
s (mixtapesink) — mixtape sink
  async-handling   rw  boolean                = false    The bin will handle Asynchronous state changes
  message-forward  rw  boolean                = false    Forwards all children messages
  viewers          r-  integer 0..2147483647  = 0        The viewers connected
  encoder          r-  string                 = ""       The H.264 encoder factory in use, or empty
```

```console
$ gst-inspect-1.0 mixtapesink | grep -E "template|Availability|x-raw"
  SINK template: 'audio'
    Availability: On request
      audio/x-raw
  SINK template: 'video'
    Availability: On request
      video/x-raw
```

`mixtape inspect` shows only the elements that have a `name`, as
[Inspect a player](cli.md#inspect-a-player) says, so give each sink one: it is also in the
address of its stream.

## Several sinks { #several-sinks }

Each `mixtapesink` is a stream of its own, with a tile for it. A `tee` sends one source to two
of them, here at two sizes. Each branch of a `tee` needs its `queue`, as in any pipeline. Only
`big` has an `audio` pad, which the source of sound reaches by the name `big.`:

```console
$ mixtape run --http 8047 "videotestsrc is-live=true pattern=smpte ! video/x-raw,width=640,height=360 \
    ! tee name=t \
    t. ! queue ! mixtapesink name=big \
    audiotestsrc is-live=true wave=ticks ! big. \
    t. ! queue ! videoscale ! video/x-raw,width=320,height=180 ! mixtapesink name=small"
Serving on http://127.0.0.1:8047
```

![The control page: the graph of the pipeline with its two mixtapesink elements, big and small, and under it the Preview strip with a live tile for each](images/preview-strip.png)

The strip has a tile for each sink, headed by its name and the size of its picture. `big` has
the Unmute control, as it has sound, and `small` has none. Click a sink in the graph to jump to
its properties, with `viewers`.

## Sound only { #audio-only }

A sink needs no `video` pad. With sound alone, its tile has no picture:

```console
$ mixtape run --http 8047 "audiotestsrc is-live=true wave=ticks ! mixtapesink name=tone"
Serving on http://127.0.0.1:8047
```

The tile for `tone` shows a short bar, with a level meter that scrolls as the sound comes, and
the unmute control. The page waits about a second and a half for a picture before it decides
there is none. The meter follows the sound whether it is muted or not. It needs the
[secure context](#secure-context) that sound needs.

![The graph and the Preview strip of the sound-only pipeline: audiotestsrc0 linked to the mixtapesink tone, and under it a dark tile headed tone, audio · mono, with a dashed level meter showing a tick, and the Unmute control](images/preview-audio.png)

Look at the tile: it is headed `tone` with "audio · mono", where a video tile has a size. The
dashes are the level meter, the raised bar is a tick passing, and Unmute is on the right.

## A file that ends { #file }

A source that ends sends an EOS. The stream sends nothing more, and the page learns of the end
from the pipeline. This writes a clip of ten seconds, with `jpegenc` and `avimux` from gst-plugins-good, and plays it from its file:

```console
$ mixtape run "videotestsrc num-buffers=300 ! jpegenc ! avimux ! filesink location=/tmp/clip.avi"
$ mixtape run --http 8047 "filesrc location=/tmp/clip.avi ! decodebin ! mixtapesink name=clip"
Serving on http://127.0.0.1:8047
```

The clip plays in real time, from the moment the server starts, whether a page watches it or
not: the sink waits for the pipeline's clock. At its end the tile keeps the last picture, dimmed,
and its status reads "ended", like that of the pipeline. A page that opens after the end gets no
frames, as none are left: its Play button plays the clip again from the start.

## Add a sink while it plays { #branch }

A sink can join a pipeline that plays, with the `branch` command of
[Changing the pipeline live](live-changes.md#cli-http): it links a chain to a new pad of a `tee`.
Here the pipeline of [Several sinks](#several-sinks) gets a third branch, which draws the edges
of the picture with `edgetv`, from gst-plugins-good. The command prints the keys of the
elements that it put in:

```console
$ rm -f /tmp/ready
$ mixtape run --http 8047 --json "videotestsrc is-live=true pattern=smpte ! video/x-raw,width=640,height=360 \
    ! tee name=t \
    t. ! queue ! mixtapesink name=big \
    audiotestsrc is-live=true wave=ticks ! big. \
    t. ! queue ! videoscale ! video/x-raw,width=320,height=180 ! mixtapesink name=small" \
    > /tmp/ready 2>/dev/null &
$ until [ -s /tmp/ready ] || ! kill -0 $!; do sleep 0.2; done
$ mixtape call 8047 branch tee=t "element=queue ! videoconvert ! edgetv ! mixtapesink name=edges"
$ mixtape call 8047 undo
$ kill -INT $!; wait
["queue2", "videoconvert0", "edgetv0", "edges"]
"branch t: queue ! videoconvert ! edgetv ! edges"
```

Before the `undo`, the page has a third tile, `edges`, and a third sink in the graph. Its tile
has no sound, as `edges` has no `audio` pad. Two swatches at the bottom of `big` and `small`
turn blue: `edgetv` takes RGB, so the tee now carries RGB, and `videotestsrc` paints those
swatches in other colours in RGB:

![The control page after the branch: a third mixtapesink, edges, in the graph, a third tile in the Preview strip, and an Undo button in the graph's header that names the branch](images/preview-branch.png)

*Undo* in the graph's header, which names the change, takes the branch out again, as `undo`
does: its tile goes with it. In the page, *+ Branch* on the `tee` makes the same change.

## Without `--http` { #without-http }

Nothing can watch a `mixtapesink` without the page, so `mixtape run` says so, once, and plays
on: the stream is dropped.

```console
$ mixtape run "videotestsrc num-buffers=30 ! mixtapesink"
warning: mixtapesink 'mixtapesink0' has no viewer without --http: its stream is dropped
```

With several sinks the one warning lists them all.

## From Python { #python }

A [`Player`](library.md#play-a-pipeline) built from a description with a `mixtapesink` serves its page with
[`serve()`](http.md#in-code), and reads the element like any other: `player.get("s.viewers")`
and `player.get("s.encoder")`. This one asks for H.264 when the element found an encoder and for
JPEG when it did not, connects as a viewer, and counts itself in `viewers`:

```python
--8<-- "examples/preview_player.py:player"
```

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
