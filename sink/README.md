# gst-plugin-mixtape

The GStreamer plugin `mixtape`, with one element, `mixtapesink`. It encodes a
pipeline's video and audio once and streams them to any number of viewers, each over
its own Unix socket.

From the repository's root, `scripts/build-sink` builds it and prints the folder to put on
`GST_PLUGIN_PATH` (not `target/release`, where cargo's `deps/` would load it twice):

```console
$ GST_PLUGIN_PATH="$(scripts/build-sink)" gst-inspect-1.0 mixtapesink
```

## The element

`mixtapesink` is a bin that acts as a sink. It has two request pads, at most one of
each:

- `video` takes `video/x-raw`. Each viewer gets it as H.264 or as JPEG. The H.264
  encoder is the first one installed of `vtenc_h264_hw`, `vtenc_h264`, `x264enc` and
  `openh264enc`. VideoToolbox and `x264enc` are set up with no B-frames and a keyframe
  at least every 60 frames; `openh264enc` keeps its defaults, which have no B-frames.
  A new viewer gets a keyframe on request with any of them.
- `audio` takes `audio/x-raw` and is encoded as Opus, at 48 kHz, in 20 ms packets.

Both branches run at the pace of the pipeline clock, so a non-live source plays in
real time. Nothing is encoded while no viewer wants it.

| Property  | Type   | Access    | Meaning                                       |
|-----------|--------|-----------|-----------------------------------------------|
| `viewers` | int    | read-only | The number of connected viewers               |
| `encoder` | string | read-only | The H.264 encoder's factory, or empty if none |

The action signal `connect(video: str, audio: bool) -> int` adds a viewer.

- `video` is `"h264"`, `"jpeg"` or `"none"`.
- It returns a Unix socket's file descriptor, which the caller owns, or -1 with a
  warning on the bus. For example, `"h264"` fails when no H.264 encoder is installed.

Each viewer has a small queue and its own writer thread, so a slow viewer stalls no
one else. Instead it loses video until the next keyframe, which it gets on request,
and its oldest audio. A viewer that closes its socket is removed. All viewers are
disconnected when the element goes to NULL or a pad is released.

## Wire protocol v1

Every message is a u32 big-endian length, then that many bytes. The first byte is the
message's kind:

- `0`, config: compact JSON, for example
  `{"protocol":1,"video":{"codec":"avc1.42c01f","width":640,"height":360},"audio":{"codec":"opus","sampleRate":48000,"numberOfChannels":2}}`.
  `video` or `audio` is `null` when the viewer gets none. The codec strings are those
  of WebCodecs, or `"jpeg"`.
- `1`, video: an H.264 access unit (Annex B, with SPS and PPS on keyframes) or a JPEG.
- `2`, audio: one Opus packet.

A media message continues with:

| Bytes | Field                                                 |
|-------|-------------------------------------------------------|
| 1     | flags: bit 0 set for a keyframe (always for JPEG and Opus) |
| 8     | i64 BE running time, in µs                            |
| 4     | u32 BE duration, in µs                                |
| rest  | the payload                                           |

A config comes before any media and again whenever it changes. A viewer's first video
message is a keyframe.
