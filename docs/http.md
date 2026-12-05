# HTTP API

The optional `http` extra (FastAPI and uvicorn) controls a player from a browser, from `curl`,
or from any program that speaks HTTP and WebSocket. It adds a control page, a REST API for the
commands and properties, and a WebSocket that streams the player's events. It is generated from
the player's model, so it exposes what [`mixtape inspect`](cli.md#inspect-a-player) prints,
for any pipeline or [player class](library.md). No threads are involved: the server runs in the
player's own asyncio loop.

```console
$ uv pip install 'mixtape[http]'
```

## Serve a player

`--http [HOST:]PORT` serves the player and plays it, until you press Ctrl-C. `HOST` defaults to
`127.0.0.1`; an IPv6 address goes in brackets. Here is a player with an alias and a command,
which `mixtape inspect` shows on the [command line](cli.md#inspect-a-player) page:

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 20, "rankSpacing": 24, "subGraphTitleMargin": {"top": 4, "bottom": 12}}}}%%
flowchart LR
  %% demo
  p0n0["audiotestsrc"]
  p0n1["<b>vol</b><br>volume"]
  p0n2["fakesink"]
  p0n0 --> p0n1
  p0n1 --> p0n2
```

```console
$ mixtape run --http 8047 examples/demo.py:Demo
Serving on http://127.0.0.1:8047
End of stream: still serving, Play starts it again
```

What ends it, and what happens on an EOS (the `Demo`'s stream ends at once, as the second line
says), an error or Ctrl-C, is on the
[command line](cli.md#the-http-option) page. After an EOS the page shows the state "ended"
and the graph, and Play starts the stream again:

![The top of the control page of the Demo player after its EOS: the state is ended, and the graph of the pipeline is below](images/ended.png)

To control a player that `mixtape run --http` serves from a shell or a script without `curl`,
`mixtape get`, `set`, `call` and `watch` use this API: see
[Control a running player](cli.md#client). `--json` makes `run` print the
[URL once it listens](cli.md#http-ready), which a script can wait for.

The commands below, which call the API with `curl`, start the server in the background, silence
its messages, wait until it answers, and stop it on their last line. That way each of them runs
alone; in a terminal of yours you would start it once, as above. They use the address
`127.0.0.1`, as a name may resolve to an IPv6 address that something else listens on.

## The control page { #the-control-page }

`GET /` is a page that is generated from the model. This is the page of the `Studio` of
[Changing the pipeline live](live-changes.md#own-command), a player of your own: a test card that
a tee sends to two sinks, and a tone. It has two aliases, `gain` and `pattern`, and two commands,
`show` and `mirror`.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 20, "rankSpacing": 24, "subGraphTitleMargin": {"top": 4, "bottom": 12}}}}%%
flowchart LR
  %% studio
  p0n0["<b>cam</b><br>videotestsrc"]
  p0n1["<b>t</b><br>tee"]
  p0n2["queue"]
  p0n3["<b>screen</b><br>fakesink"]
  p0n4["queue"]
  p0n5["videoscale"]
  p0n6["<b>thumb</b><br>fakesink"]
  p0n7["<b>tone</b><br>audiotestsrc"]
  p0n8["<b>vol</b><br>volume"]
  p0n9["<b>speaker</b><br>fakesink"]
  p0n10["video/x-raw<br>width=160<br>height=120"]
  p0n0 --> p0n1
  p0n1 --> p0n2
  p0n1 --> p0n4
  p0n2 --> p0n3
  p0n4 --> p0n5
  p0n5 --> p0n10
  p0n7 --> p0n8
  p0n8 --> p0n9
  p0n10 --> p0n6
```

```console
$ mixtape run --http 8047 examples/studio.py:Studio
Serving on http://127.0.0.1:8047
```

![The control page of the Studio player: the header says the state is playing, the graph has a tee that feeds two branches and a tone on its own, and the sections of the elements, the commands show and mirror and the properties gain and pattern are below](images/control-page.png)

- At the top, the player's name and state, the transport (play, pause, stop and an EOS), the
  position and whether the page is connected. The transport buttons, the seek bar and the *Run*
  button of a command are disabled while the command cannot run, with the reason. When the
  stream reaches its EOS the state reads "ended", also after a reload, and Play's tooltip says
  "Play again from the start": it plays the stream again.
- The pipeline graph: the elements and the links between them, drawn dashed when the element is
  not exposed. Click an element to jump to its properties and hover a link for its caps. An
  element that is not exposed is a button: hover it for *Expose*, and a click exposes it and
  jumps to its new properties.
- The same graph edits the pipeline while it plays or is stopped, with the commands of
  [Changing the pipeline live](live-changes.md). Hover a link for a **+**, which opens a form for
  a chain to put there (*Try* offers a `capsfilter` of the link's caps). Hover an element for
  *Replace* and *Remove*, a tee for *+ Branch*, and the first element of a branch for *Prune*;
  *Remove* and *Prune* run at once. Each control shows only where the element's `edits` allow
  it. *Undo* and *Redo* in the graph's header name the change they step through, such as
  `Undo insert amp after vol`, from the [history](live-changes.md#history). While the pipeline is
  paused every edit control is disabled, with the player's reason in its tooltip and in the
  graph's hint. A refused edit shows its reason in the form, or in the notices bar for *Remove*,
  *Prune*, *Undo* and *Redo*.
- A section for each exposed element, with a control for each of its properties: a switch, a
  number with a slider where the property has a range, a choice for an enum. They follow the
  pipeline live.
- On the right, a form for each command but the seven on the graph (`insert`, `remove`,
  `replace`, `branch`, `prune`, `undo` and `redo`), and the properties of the player: the
  aliases of your class (`gain`) and those of its features.
- `/` filters the properties, and "Modified" shows those that differ from their default.
- Under the graph, a Preview strip with a live tile for each `mixtapesink` of the pipeline:
  see [Watch a pipeline in the browser](preview.md).

A section of an element opens on a click, and has a control for each property, by its type. This
is `cam`, a `videotestsrc`: numbers in fields, switches for the booleans and a choice for the
`pattern`. The properties that differ from their default are blue with a dot, here `pattern` and
`is-live`, and the header counts them ("2 modified"):

![The section of the element cam, a videotestsrc, open on the control page: number fields for blocksize and num-buffers, switches for typefind, do-timestamp, automatic-eos and is-live, and a choice for pattern; pattern and is-live are blue with a dot, and the header says 2 modified](images/element-props.png)

The Preview strip needs `mixtapesink` (`mixtape[sink]`). This `StudioPreview` is the `Studio`
with `mixtapesink` for its screen and its thumbnail, so the strip plays both, with the tone as
the screen's sound:

```console
$ mixtape run --http 8047 examples/studio_preview.py:StudioPreview
Serving on http://127.0.0.1:8047
```

![The top of the control page of StudioPreview: the header says playing, the graph has the tee t feeding the mixtapesinks screen and thumb and the tone through vol into screen, and the Preview strip under it has two live tiles of the test card, screen at 640x360 with an Unmute control and thumb at 160x120](images/studio-preview.png)

Look at the Preview strip: each tile is headed by its sink's name and the size of its picture,
and only `screen` has Unmute, as only it has sound.

The graph and the element sections follow the pipeline as it changes, a `decodebin`'s elements,
new pads, links and caps, without a reload. With the `perf` feature (see
[Measuring performance](perf.md)) the page also draws the metrics, live. With
`mixtape run --assistant MODEL` it has a chat with an LLM about the pipeline: see
[the assistant](assistant.md).

## REST

| Route | What it does |
|---|---|
| `GET /api/model` | the player's `describe()`: its commands, properties and elements, as JSON (see `mixtape inspect --json`), with `unavailable`: the commands that cannot run now, with the reason |
| `GET /api/graph` | its `graph()`: the elements and the links between them, with their caps, and for each element the `edits` that its pads and links allow: `insert`, `remove`, `replace`, `branch` or `prune` |
| `GET /api/history` | its `history`: `changes`, the property sets and changes to the topology recorded, oldest first, and `position`, how many of them are applied; the commands `undo` and `redo` step through it, as [Changing the pipeline live](live-changes.md#history) shows |
| `POST /api/commands/<name>` | runs a command with the JSON object in the body as its arguments, which is optional, and returns `{"result": ...}` |
| `GET /api/elements/<element>` | the readable properties of an exposed element, as `{name: value}`; for one that is not exposed, a 404 that says [how to expose it](#expose-an-element) |
| `PATCH /api/elements/<element>` | sets properties of an element from a JSON `{name: value}`, and returns the new values |
| `GET /api/properties` | the readable properties of the player: the built-ins (`state`, `position`, `duration` and `ended`), its aliases and those of its features |
| `PATCH /api/properties` | sets some of them |
| `GET /api/schema/ws` | the [JSON Schema](#schema) of the messages of the WebSocket `/api/events`, both ways |
| `GET /docs` | the OpenAPI documentation, generated from the model |
| `GET /openapi.json` | the OpenAPI schema it is made from |

`GET /docs` loads Swagger UI from the CDN `cdn.jsdelivr.net`, and `GET /redoc`, the same
documentation as ReDoc, loads it from the same CDN, so both need the internet.
`GET /openapi.json` works offline.

Here is a player that plays a live source, started with `--set vol.volume=0.25`, which is
already in the values:

```console
$ mixtape run --http 8047 --set vol.volume=0.25 \
    "audiotestsrc is-live=true ! volume name=vol ! fakesink name=sink" 2>/dev/null &
$ until curl -sf 127.0.0.1:8047/api/model > /dev/null; do sleep 0.2; done
$ curl -s 127.0.0.1:8047/api/model | head -c 90; echo
$ curl -s 127.0.0.1:8047/api/graph; echo
$ curl -s 127.0.0.1:8047/api/elements/vol; echo
$ curl -s 127.0.0.1:8047/api/properties; echo; kill -INT $!
{"name":"Player","features":[],"commands":{"pause":{"name":"pause","description":"Pause the pipeline.","param
{"pipeline":"pipeline0","nodes":{"audiotestsrc0":{"name":"audiotestsrc0","factory":"audiotestsrc","parent":null,"bin":false,"exposed":false,"edits":["insert"]},"vol":{"name":"vol","factory":"volume","parent":null,"bin":false,"exposed":true,"edits":["insert","remove","replace"]},"sink":{"name":"sink","factory":"fakesink","parent":null,"bin":false,"exposed":true,"edits":[]}},"links":[{"source":"audiotestsrc0","source_pad":"src","sink":"vol","sink_pad":"sink","caps":"audio/x-raw, format=(string)S16LE, layout=(string)interleaved, rate=(int)44100, channels=(int)1"},{"source":"vol","source_pad":"src","sink":"sink","sink_pad":"sink","caps":"audio/x-raw, format=(string)S16LE, layout=(string)interleaved, rate=(int)44100, channels=(int)1"}]}
{"qos":false,"mute":false,"volume":0.25,"volume-full-range":0.25}
{"state":"playing","position":0.52,"duration":null,"ended":false}
```

Elements are keyed as `mixtape inspect` shows them: by their name, or by their dotted path
(`a.q`) when two share a name. A name that is not given, `audiotestsrc0`, is not exposed, so
`/api/elements/audiotestsrc0` is a 404 until you [expose it](#expose-an-element), but the graph
shows it.

The `edits` of a node are the [topology commands](live-changes.md#commands) that its pads and
links allow on it: the `vol` can have a chain put after it, be taken out or be replaced, and the
source only a chain after it, as it has no input to relink. The page draws its edit controls from
them. A paused pipeline refuses all of them the same, which `unavailable` in the model says,
and a change can still be refused for the caps: a `remove` of an encoder whose neighbours have
no caps in common.

### Expose an element { #expose-an-element }

The `expose` command exposes an element that is in the graph, by its key or its name, and the
elements of that name that come later. The 404 of an element that is there but not exposed
says so, with the command in its `hint`:

```console
$ mixtape run --http 8047 \
    "audiotestsrc is-live=true ! volume name=vol ! fakesink name=sink" 2>/dev/null &
$ until curl -sf 127.0.0.1:8047/api/model > /dev/null; do sleep 0.2; done
$ curl -s 127.0.0.1:8047/api/elements/audiotestsrc0 -w ' %{http_code}\n'
$ curl -s -X POST 127.0.0.1:8047/api/commands/expose -d '{"element": "audiotestsrc0"}'; echo
$ curl -s 127.0.0.1:8047/api/elements/audiotestsrc0 | grep -o '"freq":[0-9.]*'; kill -INT $!
{"detail":"'audiotestsrc0' is not exposed","code":"unknown_name","hint":"expose it: POST /api/commands/expose {\"element\": \"audiotestsrc0\"}"} 404
{"result":null}
"freq":440.0
```

That is how a client reaches what a bin made for itself, such as the `sink` of an
`autovideosink`, which `mixtape run --http` does not expose to begin with. A name that no
element has is the usual 404, `Unknown element 'nosuch'`, with the close names in its `hint`.
The model changes, so the WebSocket publishes a `model` event, as for any other change: see
[Events](#events-the-websocket).

### Set properties and run commands

`PATCH` takes a JSON object of values, applies them in order, and stops at the first one that is
wrong; those before it stay set. It returns the new values of what it set. A boolean property
takes `true`, `yes`, `on` and the other [words of `--set`](cli.md#booleans). `POST
/api/commands/<name>` takes the arguments of the command as a JSON object, and every command
is a route: the transport (`play`, `pause`, `stop`, `eos`, `seek`), those of your player class,
and those that elements and features add:

```console
$ mixtape run --http 8047 \
    "audiotestsrc is-live=true ! volume name=vol ! fakesink name=sink" 2>/dev/null &
$ until curl -sf 127.0.0.1:8047/api/model > /dev/null; do sleep 0.2; done
$ curl -s -X PATCH 127.0.0.1:8047/api/elements/vol -d '{"volume": 0.5, "mute": true}'; echo
$ curl -s -X POST 127.0.0.1:8047/api/commands/pause; echo
$ curl -s 127.0.0.1:8047/api/properties | grep -o '"state":"[a-z]*"'; kill -INT $!
{"volume":0.5,"mute":true}
{"result":null}
"state":"paused"
```

The aliases of a player class and its own commands work the same, in `/api/properties` and
under `/api/commands`. The `gain` alias of the `Demo` player is the `volume` of its `vol`, and
`shout` returns a result:

```console
$ mixtape run examples/demo.py:Demo --http 8047 2>/dev/null &
$ until curl -sf 127.0.0.1:8047/api/model > /dev/null; do sleep 0.2; done
$ curl -s -X PATCH 127.0.0.1:8047/api/properties -d '{"gain": 0.25}'; echo
$ curl -s 127.0.0.1:8047/api/elements/vol; echo
$ curl -s -X POST 127.0.0.1:8047/api/commands/shout -d '{"word": "hi", "times": 3}'; echo; kill -INT $!
{"gain":0.25}
{"qos":false,"mute":false,"volume":0.25,"volume-full-range":0.25}
{"result":"hihihi"}
```

### Errors

An error is `{"detail": "...", "errors": [...], "code": "...", "hint": ...}`, where `errors` is
there for a value that was refused, with what is wrong with it. `code` is the stable name of the
error, to match on: the [error codes](cli.md#error-codes) are the same ones that `--json`
prints on the command line. `hint` is a string, or `null` when there is none: for an unknown
name it is `did you mean 'a' or 'b'?` with the close names. The status says whose fault it is:

| Status | When |
|---|---|
| 404 | an unknown element, property or command name, or an element that is not [exposed](#expose-an-element) |
| 422 | a value that does not fit the property or the arguments of a command, a body that is not a JSON object, or a read-only property; on the WebSocket also a [message](#events-the-websocket) that is not a command or a set |
| 409 | a command that cannot do what was asked now, such as an EOS while the pipeline is not playing or after the stream ended ("The stream already ended"), or that [cannot run](library.md#commands-that-cannot-run) |
| 500 | the pipeline failed: `detail` has the element and its message |
| 403 | the `Host` or `Origin` of the request is refused (see [Security](#security)) |

```console
$ mixtape run --http 8047 \
    "audiotestsrc is-live=true ! volume name=vol ! fakesink name=sink" 2>/dev/null &
$ until curl -sf 127.0.0.1:8047/api/model > /dev/null; do sleep 0.2; done
$ curl -s -X PATCH 127.0.0.1:8047/api/elements/vol -d '{"volume": 11}' -w ' %{http_code}\n'
$ curl -s -X PATCH 127.0.0.1:8047/api/elements/nosuch -d '{"volume": 1}' -w ' %{http_code}\n'
$ curl -s -X PATCH 127.0.0.1:8047/api/properties -d '{"state": "null"}' -w ' %{http_code}\n'
$ curl -s -X POST 127.0.0.1:8047/api/commands/seek -d '{"position": -1}' -w ' %{http_code}\n'
$ curl -s -X POST 127.0.0.1:8047/api/commands/pause > /dev/null
$ curl -s -X POST 127.0.0.1:8047/api/commands/eos -w ' %{http_code}\n'; kill -INT $!
{"detail":"Invalid value for 'vol.volume': Input should be less than or equal to 10","errors":[{"type":"less_than_equal","loc":[],"msg":"Input should be less than or equal to 10","input":11}],"code":"invalid_value","hint":null} 422
{"detail":"Unknown element 'nosuch'","code":"unknown_name","hint":null} 404
{"detail":"'state' is read-only","code":"not_writable","hint":null} 422
{"detail":"Invalid arguments for 'seek': position: Input should be greater than or equal to 0","errors":[{"type":"greater_than_equal","loc":["position"],"msg":"Input should be greater than or equal to 0","input":-1}],"code":"invalid_value","hint":null} 422
{"detail":"EOS needs a playing pipeline that is not at its EOS","code":"command_failed","hint":null} 409
```

A name that is not there gets a 404 whose `hint` names the close ones, so a client can correct a
typo without listing the model:

```console
$ mixtape run --http 8047 \
    "audiotestsrc is-live=true ! volume name=vol ! fakesink name=sink" 2>/dev/null &
$ until curl -sf 127.0.0.1:8047/api/model > /dev/null; do sleep 0.2; done
$ curl -s -X PATCH 127.0.0.1:8047/api/elements/vol -d '{"volum": 1}' -w ' %{http_code}\n'
$ curl -s -X POST 127.0.0.1:8047/api/commands/pausee -w ' %{http_code}\n'; kill -INT $!
{"detail":"Unknown property 'volum' of element 'vol'","code":"unknown_name","hint":"did you mean 'volume'?"} 404
{"detail":"Unknown command 'pausee'","code":"unknown_name","hint":"did you mean 'pause' or 'seek'?"} 404
```

A command that says when it can run is refused with a 409 and its reason while it cannot, and
`unavailable` in the model lists those commands. This `Recorder`, from
[Writing an application](library.md#commands-that-cannot-run), can finish only after it started:

```console
$ mixtape run --http 8047 examples/lib_available.py:Recorder 2>/dev/null &
$ until curl -sf 127.0.0.1:8047/api/model > /dev/null; do sleep 0.2; done
$ curl -s 127.0.0.1:8047/api/model \
    | python3 -c 'import json, sys; print(json.load(sys.stdin)["unavailable"]["finish"])'
$ curl -s -X POST 127.0.0.1:8047/api/commands/finish -w ' %{http_code}\n'
$ curl -s -X POST 127.0.0.1:8047/api/commands/start > /dev/null
$ curl -s -X POST 127.0.0.1:8047/api/commands/finish -w ' %{http_code}\n'; kill -INT $!
Not recording
{"detail":"Not recording","code":"command_failed","hint":null} 409
{"result":null} 200
```

A pipeline that cannot play does not stop the server. Its error is printed when it happens, and
the API answers with 500 when a command needs the pipeline, while the model and the values stay
readable:

```console
$ mixtape run --http 8047 "filesrc location=/tmp/missing.mp4 ! fakesink" 2>/dev/null &
$ until curl -sf 127.0.0.1:8047/api/model > /dev/null; do sleep 0.2; done
$ curl -s -X POST 127.0.0.1:8047/api/commands/play -w ' %{http_code}\n'
$ curl -s 127.0.0.1:8047/api/properties -w ' %{http_code}\n'; kill -INT $!
{"detail":"filesrc0: Resource not found.","code":"pipeline_error","hint":null} 500
{"state":"null","position":null,"duration":null,"ended":false} 200
```

## Events: the WebSocket

`WS /api/events` sends what happens to the player as JSON, one object in each message, and takes
commands and values to set. Each message is a model of
[`mixtape.interfaces.protocol`](reference.md#mixtape.interfaces.protocol), and
[its JSON Schema](#schema) lists them all. It sends first what a page needs to draw itself:

1. `{"type": "model", "model": {...}}`, as `GET /api/model`,
2. `{"type": "values", "values": {path: value}}`, every readable property,
3. `{"type": "graph", "graph": {...}}`, as `GET /api/graph`,
4. `{"type": "history", "history": {...}}`, as `GET /api/history`,
5. and, when the pipeline has already failed, the `error` that stopped it.

Then come the events, as they happen:

| `type` | When | Fields |
|---|---|---|
| `state` | the pipeline changes state | `old`, `new`, `pending` |
| `property` | a property changes, from anywhere; the built-in `ended` too, when the stream reaches its EOS (`true`) and when it starts again (`false`) | `path`, `element`, `property`, `value` (`null` for one that is computed; `element` and `property` are `null` for `ended`) |
| `position` | once on connecting, then when the position or the duration changes, read four times a second | `position`, `duration` in seconds |
| `eos` | the stream ended, just after the `property` message that sets `ended` to `true` | |
| `error`, `warning` | a message on the bus | `source`, `message`, `debug` |
| `graph` | the pipeline's shape changes | the new `graph` |
| `model` | the exposed elements change | the new `model`, and the `values` of the elements it adds |
| `commands` | the commands that [cannot run](library.md#commands-that-cannot-run) change | `unavailable`, `{name: reason}` for each command that cannot run now |
| `history` | a property set is recorded in the history, or merged into the last change, or a change is undone or redone | the new `history`, as `GET /api/history` |

The client sends `{"id": 1, "command": "play", "args": {}}` to run a command, and
`{"id": 2, "set": {"vol.volume": 0.5}}` to set properties, which are applied in order. The
server answers each with a `reply` message, `{"type": "reply", "id": 1, "result": ...}`, or with
`"error": {"status": 404, "detail": "...", "code": "unknown_name", "hint": null}` instead of
`result`, which is the body the REST API would return, with its `status`. A command that takes
time, like `play`, does not stop the events from streaming, and its reply comes when it is done.

A message that is not a command or a set gets a 422 `invalid_value` in its `reply`, and its
`detail` names what is wrong: `Invalid message: Must be an object with "command" or "set"`, or
`Invalid message: args: Input should be a valid dictionary` for `"args": [1]`, where `errors`
locates each problem in the message (`["args"]`). A message that is not JSON is `Invalid JSON:`
and the parser's reason. The socket stays open after any of them.

This program connects, and sends a `set`, a command that does not exist and a `play`. The
replies are keyed by `id`, as the order that they and the events arrive in is not fixed:

```python
--8<-- "examples/http_events.py:client"
```

### The schema of the messages { #schema }

`GET /api/schema/ws` returns the [JSON Schema](https://json-schema.org/) (draft 2020-12) of the
messages, both ways, and [`mixtape schema ws`](cli.md#schema) prints the same document with no
server and no GStreamer. Its `$defs` has one definition for each message, with the docstring of
its model as its `description`, and two unions: `ServerMessage`, whose messages a client tells
apart by `type`, and `ClientMessage`, a command or a set. A client in another language can
generate its types from it, or check the messages it sends and receives against it with any JSON
Schema validator. A field with a default is sent only when it was given, and NaN and infinities
are sent as `null`. This prints the `type` of each message of the server, from a server that
plays a live source:

```console
$ mixtape run --http 8047 "audiotestsrc is-live=true ! fakesink" 2>/dev/null &
$ until curl -sf 127.0.0.1:8047/api/model > /dev/null; do sleep 0.2; done
$ curl -s 127.0.0.1:8047/api/schema/ws \
    | python3 -c 'import json, sys; print(*json.load(sys.stdin)["$defs"]["ServerMessage"]["discriminator"]["mapping"])'; kill -INT $!
model values graph history state property eos error warning position commands reply
```

### A pipeline that changes shape

Some pipelines are not the same when they play as when they were built: a `decodebin` adds the
elements it needs once it knows what it is decoding, and pads appear and links are made. Each
time the shape changes, the socket sends a `graph` message, and a `model` message when the
exposed elements are not the same, with the `values` of the ones that were added, so a client
needs no other request. The `decodebin` elements are never named by you, so this one is played
with `expose_all`, which exposes them:

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 20, "rankSpacing": 24, "subGraphTitleMargin": {"top": 4, "bottom": 12}}}}%%
flowchart LR
  %% shape
  subgraph p0["the recorder"]
    p0n0["audiotestsrc"]
    p0n1["wavenc"]
    p0n2["filesink"]
  end
  subgraph p1["the player"]
    p1n0["filesrc"]
    p1n1["<b>dec</b><br>decodebin"]
    p1n3["fakesink"]
  end
  p0n0 --> p0n1
  p0n1 --> p0n2
  p1n0 --> p1n1
  p0n2 -. "tone.wav" .-> p1n0
  p1n1 -. "once decoded" .-> p1n3
```

```python
--8<-- "examples/http_shape.py:watch"
```

## Streams: the WebSocket of a mixtapesink { #streams }

`WS /api/streams/{element}` sends the video and audio that a [`mixtapesink`](preview.md) encodes,
to a browser or a program. `{element}` is the key of the element, as in
`/api/elements/{element}`, with `%2F` for a `/`. It is looked up when the client connects, so a
sink that a [live change](live-changes.md) adds can be watched. Two options in the query:

| Option | Values | What it does |
|---|---|---|
| `video` | `h264` (the default), `jpeg`, `none` | what to watch; `jpeg` needs no H.264 encoder |
| `audio` | `1` (the default), `0` | whether to hear it |

The server sends one binary message for each message of the element's protocol, and reads
nothing from the client. Byte 0 is the kind:

- `0`, a config: JSON, sent first and again when the stream changes, such as
  `{"protocol":1,"video":{"codec":"jpeg","width":320,"height":240},"audio":null}`. `video` or
  `audio` is `null` when the client gets none. A codec is a WebCodecs string, such as
  `avc1.4d000d` or `opus` (always at 48 kHz), or `jpeg`.
- `1`, video, and `2`, audio: byte 1 is the flags (bit 0: the payload decodes on its own, as a
  key frame of H.264 does, and every JPEG and Opus packet), then the running time in µs as an
  i64 and the duration in µs as a u32, both big-endian, then the payload: an H.264 access unit
  in Annex B, with its SPS and PPS on key frames, a JPEG, or an Opus packet. The first video
  message is a key frame.

The server closes the socket with a reason, and a code that says whose side it is:

| Code | When |
|---|---|
| 1008 | an element that is unknown or is no `mixtapesink`, a bad option, or a viewer that the element refused, as when there is no H.264 encoder (its warning says why) |
| 1001 | the element ends the stream: it went to NULL, or its pad was released |
| 1013 | the client took more than 10 s to read one message |

The `Host` and `Origin` of the handshake are checked as for `/api/events` (see
[Security](#security)). [Watch a pipeline in the browser](preview.md#read-the-stream) has a
program that reads a stream.

## Security { #security }

There is no authentication. The server binds to `127.0.0.1` by default, and binding it to
another address says so, as anyone who can reach the port can control the player:

```console
$ mixtape run --http 0.0.0.0:8047 "videotestsrc is-live=true ! fakesink" 2>&1 &
$ until curl -sf 127.0.0.1:8047/api/model > /dev/null; do sleep 0.2; done
$ kill -INT $!
$ wait $!
warning: serving on 0.0.0.0 without authentication: anyone who can reach it can control the player
Serving on http://0.0.0.0:8047
Interrupt: stopping (EOS)…
```

What the server does check keeps another site that you have open in your browser from reaching
a player on your machine, by a cross-origin request or by DNS rebinding:

- A request whose `Origin` is not the `Host` it was sent to is refused with 403. Browsers send an
  `Origin` and `curl` does not, so `curl` and your programs pass.
- A request whose `Host` is a DNS name is refused with 403, except the loopback name and this
  machine's own name and the names you list with [`--allow-host`](#allow-host), so that a name
  that was rebound to your address does not pass. Bound to a loopback address, the `Host` must
  be a loopback one as well, or a name you listed with `--allow-host`.
- The WebSockets, `/api/events` and [`/api/streams/{element}`](#streams), are checked the same
  way, and a connection that is refused gets a 403 at the handshake: it never opens.

```console
$ mixtape run --http 8047 "videotestsrc is-live=true ! fakesink" 2>/dev/null &
$ until curl -sf 127.0.0.1:8047/api/model > /dev/null; do sleep 0.2; done
$ curl -s -H "Origin: http://evil.example" 127.0.0.1:8047/api/properties -w ' %{http_code}\n'
$ curl -s -H "Host: evil.example" 127.0.0.1:8047/api/properties -w ' %{http_code}\n'
$ curl -s -H "Origin: http://127.0.0.1:8047" 127.0.0.1:8047/api/properties -w ' %{http_code}\n'; kill -INT $!
{"detail":"Origin 'http://evil.example' does not match Host '127.0.0.1:8047'","code":"forbidden","hint":null} 403
{"detail":"Host 'evil.example' is not allowed","code":"forbidden","hint":null} 403
{"state":"playing","position":0.51,"duration":null,"ended":false} 200
```

### A name of your own: `--allow-host` { #allow-host }

A reverse proxy, a fully qualified domain name or a Tailscale name
(`box.tail1234.ts.net`) forwards a `Host` that is not this machine's, and gets a 403.
`--allow-host NAME` accepts that name too, on a loopback bind as well, which is where a proxy on
the same machine, or `tailscale serve`, forwards to. Give it once for each name: the match is
exact, without a port and without wildcards, and does not depend on the case. The `Origin`
rule stays, so a page at `https://NAME` works when the proxy forwards the `Host` it received
(`NAME`, or `NAME:PORT` when the page's address has a port), and not when it replaces it with
the address of the server. This is a check of names, **not authentication**: anyone who can
reach the server and sends that `Host` controls the player.

```console
$ mixtape run --http 8047 --allow-host box.example "videotestsrc is-live=true ! fakesink" 2>/dev/null &
$ until curl -sf 127.0.0.1:8047/api/model > /dev/null; do sleep 0.2; done
$ curl -s -H "Host: box.example" 127.0.0.1:8047/api/properties -w ' %{http_code}\n'
$ curl -s -H "Host: other.example" 127.0.0.1:8047/api/properties -w ' %{http_code}\n'; kill -INT $!
{"state":"playing","position":0.51,"duration":null,"ended":false} 200
{"detail":"Host 'other.example' is not allowed","code":"forbidden","hint":null} 403
```

In code, `serve(player, host, port, allowed_hosts=["box.example"])` and
`create_app(player, host=..., allowed_hosts=[...])` take the same names.

## In code

`mixtape run --http` is [`serve()`](reference.md#mixtape.interfaces.http.serve) with the signal
handling of a command line. In a program of yours, `serve(player, host, port)` is an async
context manager that serves the player in the running loop until its block ends. It returns
once the server listens, with where it listens: the port `0` asks the system for a free one, and `listening.url` says which. It raises
`OSError` when the address is taken.

The server runs in the player's loop, so a client in the same program, as here, must not block
it:

```python
--8<-- "examples/http_serve.py:serve"
```

A program that serves until it is stopped waits for what stops it inside the block, such as
a signal, as `mixtape run --http` does, and [`create_app(player, host=...)`](reference.md#mixtape.interfaces.http.create_app) returns the FastAPI app, if you
have a server of your own to put it in.
