# Changelog
All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## 0.9.1 (unreleased)

### Breaking
- `undo` and `redo` are built-in commands now, and `history` and `revert` new members of
  `Player`: a subclass's own command, method or attribute of one of these names replaces the
  built-in one. So do `insert`, `remove`, `replace`, `branch` and `prune`, and the class
  attribute `edit_timeout`.
- `ChangeSpec`, an entry of `HistorySpec.changes`, is a union discriminated by `kind` now: code
  that reads `path`, `old` or `new` checks for `SetChangeSpec` (`kind == "set"`) first.
- The WebSocket and `mixtape run --events jsonl` send a fourth message first, `history`, after
  `graph`; a client that reads exactly three before the events must read four.
- The assistant's undo (the chat's `undone` message) lists each change as `{"label"[, "error"]}`,
  not `{"path", "value"[, "error"]}`.

### Added
- A history of the player's changes: `Player.history`, a plain-data `HistorySpec` of the
  property sets recorded, oldest first, each with its `kind` (`set`), `label`, `origin`, `path`,
  `old` and `new` value, and the `position` up to which they are applied. `Player.set` records a
  readable property that changed (with `record=False`, it does not); sets of the same path and
  origin less than 2 s apart merge into one change, and one that goes back to the value before
  removes it. A new change drops the undone ones, and the oldest go past 100.
- `undo` and `redo`, built-in commands that step through the history and return the label of
  the change, such as `"set vol.volume"`. With nothing to undo or redo, they cannot run
  ("Nothing to undo"); a change that fails stays where it was, with a `CommandError`.
- `GET /api/history`, a `history` message of the WebSocket and `--events jsonl` whenever the
  history changes, and the `HistoryChanged` event.
- `Player.revert(origin)` undoes the applied changes of one origin, the last first, and removes
  them from the history; `mixtape.player.history.origin` is the context variable that sets the
  origin of the changes made in its context.
- A built-in command whose return type is plain JSON has a `result` in its spec and returns it:
  `undo` and `redo` do, `play` and the other state changes still return nothing.
- Changes to the topology while the pipeline plays or is stopped, as built-in commands:
  `insert(element, after)` puts a chain of elements in `gst-launch` syntax after a src pad,
  `remove(element)` takes one out, `replace(element, by)` swaps it, `branch(tee, element)` links
  a chain that ends in a sink to a new pad of a tee and `prune(element)` takes such a branch
  off. While the pipeline plays, an insert waits for a pause in the data, and what goes drains
  first, with an EOS that does not reach the sinks (but a pruned branch's sink, so a muxer
  finishes its file), for up to `Player.edit_timeout` seconds (5); a drain that takes longer
  logs a warning and switches anyway; when the data does not pause within another
  `edit_timeout` either, the change fails, and what was sent the EOS may no longer pass data. Where the new link does not take the
  caps that flow now, the data is held back until upstream switches to caps it takes, for up to
  `edit_timeout` too; upstream that does not switch (a decoder that offers caps it never
  sends) has the change refused and the links put back. Each is a change of the history
  (`InsertChangeSpec` and the others), with the elements as plain data, and undone and redone
  with the elements under their names and properties. A chain that does not parse, has a name
  the pipeline has (but those it replaces), or has no caps in common with what it links to, and
  an element that is not one-in one-out, is inside a bin such as `decodebin` or that a `prop`
  aliases, are refused with nothing changed; so is any change while the pipeline is paused or
  changes state, or while another runs. `revert` keeps a change applied when a later change of
  another origin names one of its elements.
- `mixtapesink`, a GStreamer element written in Rust, to watch a pipeline in the browser: end a
  branch with `... ! mixtapesink`. It has request pads `video` and `audio`, read-only
  properties `viewers` and `encoder`, and an action signal `connect`. It encodes H.264
  (VideoToolbox, else `x264enc` or `openh264enc`, whichever is installed) or JPEG, and Opus,
  only while someone watches, and it paces to the pipeline clock, so a file plays in real time.
  mixtape ships no encoder: `x264enc` is GPL, from gst-plugins-ugly.
- The optional package `mixtape-sink`, which holds the element, and the extra `sink` that
  installs it (`pip install "mixtape[sink]"`): wheels for macOS arm64 (linked to GStreamer by
  `@rpath`: it loads Homebrew's, or that of `mixtape[gst]`) and Linux x86_64 and aarch64
  (glibc 2.39 or newer), and a source package built with cargo elsewhere. mixtape loads it
  with no `GST_PLUGIN_PATH`; only `gst-launch-1.0` and `gst-inspect-1.0` need it, set to
  `mixtape_sink.plugin_dir()` (with `mixtape[gst]`, `GST_PLUGIN_PATH_1_0`).
- `WS /api/streams/{element}?video=h264|jpeg|none&audio=0|1`, the stream of a `mixtapesink` as
  binary messages (a config, video and audio), with the same `Host` and `Origin` checks as the
  other routes.
- A Preview strip under the graph of the control page, with a live tile for each `mixtapesink`
  and an unmute control. WebCodecs needs a secure context: over plain `http` at the address of
  another machine the page shows JPEG with no audio.
- `mixtape run` warns `mixtapesink 'x' has no viewer without --http: its stream is dropped`,
  once for all the sinks of a pipeline.
- `NodeSpec.edits`, in `GET /api/graph`, the `graph` message and `Player.graph()`: for each
  element, the topology commands that its pads and links allow on it (`insert`, `remove`,
  `replace`, `branch`, `prune`). A paused pipeline refuses them all the same, as `unavailable`
  says.
- The control page edits the pipeline on its graph: a **+** on a link inserts a chain there, an
  element has *Replace* and *Remove* tags, a tee *+ Branch* and a branch's first element *Prune*,
  each only where its `edits` allow it, and *Undo* and *Redo* in the graph's header name the
  change they step through. They are disabled, with the reason, while the pipeline is paused, and
  a refused edit shows its reason. `insert`, `remove`, `replace`, `branch`, `prune`, `undo` and
  `redo` no longer have a form in the page's Commands column.
- `await Player.persist(path)` and `mixtape run --edits FILE` keep the player's changes across
  restarts. The applied changes of the history (property sets and the five topology edits) and
  the names exposed with `expose` are saved in a JSON file, `EditsSpec`, 0.2 s after each
  change: whole, to `FILE.tmp` and then renamed over `FILE`, readable by its owner only, with
  a lock on `FILE.lock` so that one player keeps a file. Undone changes are not saved, and the
  changes past the history's 100 are kept in `base`. When the file exists, they are made again
  in order while the pipeline is stopped, after `--set`; a change that fails, and those after
  it, wait until the pipeline plays and are tried once more, then dropped with a warning.
  `mixtape run` prints `Made N saved changes again` on stderr (not with `--json`). A file saved
  for another pipeline description, one that cannot be read, or one that another player keeps
  raises `EditsError` (`edits_error`, exit status 2), and the file is left as it is. It keeps
  configuration, not execution: buffers, the play position and a `filesink`'s file start fresh.
  The docs have a systemd unit and a launchd job that restart `mixtape run` after a crash.
- `mixtape run --assistant NAME`: NAME is also a provider, `anthropic` or `openai`, for mixtape's
  default model of it (`DEFAULT_MODELS`, exported from `mixtape.interfaces.assistant`:
  `anthropic:claude-sonnet-5-5`, `openai:gpt-6.2-sol`), or `auto`, for the provider of the key.
  `MIXTAPE_ASSISTANT_KEY` is the API key of any provider and wins over the provider's own
  variable; it is read from the environment only, and goes to the provider's client only. A key
  whose prefix is another provider's than the model's, or an admin key, is refused, and so is
  `auto` when it cannot tell the provider (`assistant_key`, exit status 2). A model that
  pydanticAI marks deprecated gets a warning at the start (`model_deprecated`), and starts
  anyway: a model past its retirement date fails at the first chat.
  `Assistant(player, model, api_key=...)` takes the key, and raises `AssistantKeyError`. A
  change of a default model will have a line here.
- Config files: `mixtape run`, `mixtape inspect` and `mixtape perf compare` read the defaults of
  their options from a `mixtape.toml`, or a `[tool.mixtape]` table of a `pyproject.toml`, found
  from the current folder up to the one that has `.git`, and from the user's
  `$XDG_CONFIG_HOME/mixtape/mixtape.toml` (`~/.config/mixtape/mixtape.toml`). The keys are the
  options' long names and `target`, at the top of the file or in `[run]`, `[inspect]` and
  `[perf.compare]`. A flag beats a file, and replaces a list of it. A command that took
  settings from a file prints `Settings from ./mixtape.toml: target, http` on stderr, and an
  error in a file names the file and the key (`config_error`, exit status 2); with `--json`
  the line is a `config_settings` warning. A file cannot set
  `json`, `events`, `verbose` or a key that looks like a secret. See [Config files](config.md).
- Named pipelines: `[pipelines.NAME]` in a config file, run with `mixtape run @NAME` and
  `mixtape inspect @NAME`; a file whose `target` is `"@NAME"` makes it the default. An unknown
  name is `bad_target`.
- `mixtape config [--json]` shows the files that the commands read and each setting with the
  file and key it comes from, checks every value with its option's parser, and masks
  `MIXTAPE_ASSISTANT_KEY`.
- `--config FILE` and `--no-config`, before or after the command, and the variables
  `MIXTAPE_CONFIG_FILE` and `MIXTAPE_NO_CONFIG`, choose the config file or turn the files off.
  When a folder has a `mixtape.toml` and a `[tool.mixtape]` table, the table is ignored, with a
  warning (`config_ignored`), as is a project file that another user owns.
- The extra `gst` (`mixtape[gst]`, macOS only) installs GStreamer 1.28, PyGObject 3.50 and
  gst-python from GStreamer's own PyPI wheels, with the plugins mixtape uses (x264enc, vtenc,
  Opus, webrtcsink and the gst-plugins-rs tracers of `perf`), so uv alone runs mixtape, with
  `uv tool install "mixtape[gst]"`, `uvx --from "mixtape[gst]" mixtape run ...` or a venv with
  no `--system-site-packages`. It downloads about 320 MB, takes about 1 GB for each environment,
  includes the GPL x264 encoder, and its first start in an environment, which builds GStreamer's
  plugin registry, takes 0.5 to 2 minutes: mixtape logs `GStreamer is building its plugin
  registry: the first start takes up to a few minutes`. The installer uses it on macOS; by
  hand, Homebrew stays the first way, and apt on Linux, which has no wheels. The wheels' `gst-inspect-1.0` fails without a
  terminal (use `mixtape inspect`), and CI has a job, `macOS (uv wheels)`, beside
  `macOS (Homebrew)`. See [Install](index.md#macos-without-homebrew).
- `MIXTAPE_GST=wheels scripts/check`, `scripts/wheel-smoke` and `scripts/sink-wheel-smoke` run
  the checks and the smoke tests on those wheels; see CONTRIBUTING.md.
- The messages of the WebSocket `/api/events` as pydantic models, one for each, in
  `mixtape.interfaces.protocol`: `ServerMessage` (told apart by `type`) and `ClientMessage`
  (`CommandRequest` or `SetRequest`) are the unions of them. The wire format is the same.
- `mixtape schema ws` prints the JSON Schema of those messages, both ways, and
  `GET /api/schema/ws` returns it from a server that `mixtape run --http` serves. A client can
  generate its types from it or validate with it.

### Changed
- The error of a bad message on the WebSocket names what is wrong, with pydantic's reason: its
  `detail` is, for example, `Invalid message: args: Input should be a valid dictionary` or
  `Invalid message: Must be an object with "command" or "set"`, where it was one fixed text for
  each kind of fault (`A message needs "command" or "set"`), and its `errors` now locate the
  problem in the message (`["args"]`). The status (422) and the code (`invalid_value`) are the
  same.
- The error of a missing PyGObject or GStreamer says where they come from: `error: mixtape needs
  PyGObject and GStreamer 1.0, from the system Python or on macOS from mixtape[gst]: see
  https://shashi.to/mixtape/troubleshooting/`. Its code, `no_gstreamer`, is the same.
- The docs and `--help` name `anthropic:claude-sonnet-5-5` and `openai:gpt-6.2-sol`, not
  `claude-sonnet-4-5` (retired by Anthropic on 2026-11-30) and `gpt-5` (which OpenAI shuts down
  on 2026-12-11).
- The assistant's changes are the history's, with the origin `assistant`: its undo reverts
  those only, the user's stay, and the user can also undo them one by one. A kept `perf.trial`
  is one change per property it set; a trial that is not kept, and `mixtape run --set`, are none.
- The player watches the properties of the exposed elements with GStreamer's property notify
  watch, which reads a changed value and posts it on the bus in C, not with a Python `notify::`
  handler. A property that changes on a streaming thread, such as `identity`'s `last-message` on
  every buffer, no longer holds that thread until the loop lets go of the GIL: with the loop
  busy for 100 ms at a time, 10 to 40% of the buffers of a 100 fps stream came over 20 ms late,
  now 1 of about 110 at most. The `PropertyChanged` events are the same.
  Its `PROPERTY_NOTIFY` messages are not passed on to `add_handler`'s handlers or as `Message`
  events, nor is one of a watch of your own of the same property, with the value.
- A stop handles the messages already on the bus before it, which GStreamer drops on the way
  to NULL: a property set just before is published, and an error or EOS that came is handled.
  The player opens the bus again once the pipeline is in NULL, as GStreamer closes it until
  the next start: the messages posted while stopped, a property changed then included, reach
  the loop and the handlers of `add_handler`.

### Fixed
- `play()` returns after the `StateChanged` to `playing` is published, so a WebSocket's reply to
  `play` comes after it. On a busy machine, a pipeline that prerolled on its own thread before
  the loop read its messages ended the wait first.
- A play right after a stop that fails is not left waiting for its state forever: the bus
  GStreamer flushes for the failed stop is reopened before the play runs.
- A play asked while a start that failed was not handled yet decides the state. On a
  busy machine, GstBin's retry could leave the pipeline playing before the loop read the
  failure: the play changed nothing, and the failure then stopped the pipeline.

## 0.9.0 (2026-12-03)

### Breaking
- `mixtape.events.Error` and `mixtape.events.Warning` are now `ElementError` and
  `ElementWarning`, as they shadowed Python's builtins. The old names are gone, with no alias;
  the `error` and `warning` messages of the WebSocket and `--events jsonl` are unchanged.
- `play()` at the EOS plays the stream again from the start, through READY, as `play_until_eos()`
  did; it was a no-op. Every source starts again, live ones too, and a `filesink` opens its file
  again and writes it from the start.
- `ended` is a built-in property now: a player's own property or alias named `ended`, or an
  attribute `ended` set on a `Player` subclass, clashes with it.

### Added
- `ended`, a built-in read-only property (`bool`, `Player.ended`): whether the stream reached
  its EOS and has not started again since (a flushing `seek`, a change down to READY or NULL,
  an error, or a `play` at the EOS starts it again). It is in `GET /api/properties`, the
  WebSocket's `values`, `mixtape get PORT ended` and the properties of `mixtape inspect`, and
  it is published as a `PropertyChanged` event, a `property` message, with the path `ended`
  and no element, whenever it changes. The `Eos` event and the `eos` message are unchanged.
- `mixtape run --http PORT --assistant MODEL` adds a chat to the control page: a pydanticAI
  agent (`anthropic:claude-sonnet-4-5`, `openai:gpt-5`, with the provider's key in the
  environment; the `assistant` extra) with two tools, `api`, which calls the HTTP API, and
  `logs`, which reads Python's logging, the bus events and GStreamer's debug lines. It reads,
  sets properties and runs `play`, `pause` and `perf.trial` on its own, asks on the page before
  any other command or a debug level above INFO, and journals the properties it changes, which
  the page undoes. It is served on loopback only: `--assistant` with a non-loopback address or
  `--allow-host` is a usage error (`assistant_not_loopback`), and a model it cannot make
  exits 2 (`assistant_model`). The WebSocket `/api/assistant/chat` is the page's, not API.
- `perf.trial`, a command of the `perf` feature: it sets properties on the playing pipeline,
  measures before, during and after, and puts them back (always, unless `keep`; also on a
  cancel, a state change, the EOS and an error). `changes` is before against during, `drift`
  is before against after, which shows the noise. One runs at a time.
- `mixtape run --http --allow-host NAME` (repeatable), `serve(..., allowed_hosts=[...])` and
  `create_app(..., allowed_hosts=[...])` accept more names in the `Host` header, as a reverse
  proxy's or a Tailscale name, which got a 403. It is a check of names, not authentication.
  `--allow-host` without `--http` is a usage error.
- `Player.from_description()` without a description builds the class's own `description`:
  `Testcard.from_description()`.
- `mixtape run --set` of a property the player does not have suggests the closest ones it has:
  `unknown property 'src.patern': did you mean 'src.pattern'?`.
- The WebRTC example takes `--stun URL`, a STUN server for peers behind NAT (none by default).
- The docs site has an `llms.txt` and an `llms-full.txt`, generated from its pages, and a
  Concepts page: a player, its model, its threads, features and the tracers once per process.
  Its source links point at the commit the site is built from, and PyPI links to it.
- `@command(when=check)` says when a command can run: `check(self)` returns `True`, or the
  reason it cannot. `Player.unavailable()` lists the commands that cannot run, `describe()`,
  `mixtape inspect --json` and `GET /api/model` have it as `unavailable`, and `invoke` refuses
  such a command with a `CommandError` (409 over HTTP) that has the reason. The player
  publishes a `CommandsChanged` event, sent by the WebSocket as a `commands` message, when the
  list changes; `Player.update_commands()` checks again for a condition it cannot see. A check
  that raises, or returns anything but `True`, `False` or a non-empty string, makes its command
  unavailable, and the first one is logged. The control page disables the commands that cannot
  run. `play`, `pause` and `stop` cannot run while a state change is stuck, `eos` needs a
  playing pipeline that is not at its EOS, and `seek` a paused or playing pipeline that answers
  a seeking query.
- `perf`: `summary.json` has `lost`, the times the debug log dropped lines before `perf` read
  them, so that some tracer records are missing, and `format_version: 1`; `index.json` has
  `format_version: 1`. A reader takes a document without one as 1; it changes only when a field
  is renamed or removed. `mixtape run` logs a warning with the count at the end, and a budget
  failure of a test that lost lines says that its numbers are incomplete.
- `mixtape perf compare --json` (and `compare.json` of `--mixtape-perf-baseline`): `lost`, a
  list of `{"side", "test", "lost"}` for sessions or `{"side", "lost"}` for runs, with `side`
  `"base"` or `"new"`; the text has a "Lost log lines" section. A lossy run is marked, never
  failed: the exit status stays 0, 1 or 2. Fields are still only added.
- `mixtape run --timeout SECONDS` stops the run with an EOS, as a first Ctrl-C does, and exits
  124 (as `timeout(1)`); with `--http` it stops serving too. A second Ctrl-C still exits 130, and
  a pipeline error before the time is up still exits 1.
- `mixtape run --events jsonl` prints the model, the values and the graph, then every event, one
  JSON object per line on stdout, in the shapes that the WebSocket `/api/events` sends.
- `mixtape run --json` prints an error as one JSON line on stderr, `{"error": {"code",
  "message", "hint"}}`, and drops the notices; with `--http` it prints `{"url": "http://…"}` on
  stdout once the server listens, so `--http 0` (any free port) is scriptable. `inspect --json` and
  `perf compare --json` print their errors this way too.
- Every error has a stable `code`: the library's (`unknown_name`, `invalid_value`, `not_readable`,
  `not_writable`, `command_failed`, `state_change_failed`, `pipeline_error`, `internal`,
  `model_error`, `invalid_description`, `feature_error`) and the command line's own (`usage`,
  `bad_target`, `missing_extra`, `no_gstreamer`, `address_in_use`, `listen_failed`,
  `connection_failed`, `bad_response`, `timeout`). The HTTP error bodies and the WebSocket error
  replies have `code` and `hint` (`forbidden` is HTTP only), `null` when there is no hint; the
  existing fields are unchanged. An unknown name gets a `did you mean` hint.
- `mixtape get`, `set`, `call` and `watch` control a player that `mixtape run --http` serves, as
  `[HOST:]PORT` or a URL: `PATH=VALUE` is a string that the server converts, `PATH:=JSON` a JSON
  value. They exit 2 when the server refuses a name or a value, and 1 when it cannot be reached or
  cannot do it. `get`, `set` and `call` need neither GStreamer, PyGObject nor the `http` extra.
  `watch` needs the extra.
- Features have a host API: `Feature.spawn(coro)` starts a task whose failure is logged and
  that is cancelled after `detach`, `Feature.call_soon(callback, *args)` hands a call from any
  thread to the loop, and `Player.element_keys()` and `Player.pipeline_description` replace
  reaching into the player's private names.

### Changed
- The control page's state reads "ended" at the EOS, also after a reload, and the tooltip of
  Play says "Play again from the start"; the separate EOS tag is gone.
- `eos` at the EOS is refused with `The stream already ended`; the old message stays for a
  pipeline that is not playing. `perf.trial` is unavailable at the EOS (`the stream ended: play
  it again first`).
- The assistant sees `ended` in its overview, and asks the user before a `play` at the EOS.
- `mixtape run --http` prints `End of stream: still serving, Play starts it again` on stderr at
  the EOS, not after the stop of a Ctrl-C or `--timeout`.
- `GET /api/assistant`, the page's, answers 200 with `{"model": null, "changes": 0}` on a server
  without an assistant, not a 404, which a browser logs as an error on every page.
- The result of a command is encoded with pydantic's `to_jsonable_python`, not FastAPI's
  `jsonable_encoder`, as the `command.result` schema says. A `timedelta` is an ISO 8601 duration
  (`"PT1.5S"`) and a `Decimal` a string. A command that returns an object pydantic cannot
  serialize (a plain object, a `Gst.Caps` or a `Gst.Structure`) gets a 500 `internal` error.
- `perf compare` of a document with a newer `format_version`, or without the fields it reads,
  is a usage error (exit status 2).
- `--mixtape-perf` with `pytest-xdist` workers (`-n` above 0) is a usage error: the workers
  share the cores, so their numbers would not compare with a serial baseline.
- `perf` keeps 4 MiB of the debug log of each thread instead of 1 MiB: a WebRTC call logged
  more than 1 MiB on one thread between two reads and lost tracer records.
- `invoke("play")`, `"pause"` or `"stop"` while a state change is stuck raises a
  `CommandError` instead of a `PlayerSetStateError`, as every command that cannot run does.
  Calling `play()`, `pause()` or `stop()` still raises `PlayerSetStateError`.
- `teardown()`, and leaving `async with`, fails the waits it ends, a pending `play()` or
  `play_until_eos()`, with `PlayerSetStateError("The player was torn down")` instead of
  cancelling them with `CancelledError`.
- The spec types (`PlayerSpec`, `PropSpec` and the rest) are in `mixtape.spec`, not
  `mixtape.model`; `mixtape.perf.{collect,reader,record}` are now under `mixtape.features.perf`;
  the web assets and uPlot are in `mixtape/web/`.

### Fixed
- An element that fails its start without posting an error is named in
  `Could not set the pipeline to playing: f failed` every time: the player waits for the retry
  GStreamer queues after undoing the change, which fails it again, and lost the name when that
  retry was slow, as with a tracer on its path.
- `perf` prints the debug log only in place of GStreamer's default logger: when other code
  removed that logger first (a Sentry tracer does, and raises the levels for its own), it
  printed the lines GStreamer would not have. It no longer prints the warning
  `No value transform to serialize field 'gerror'`, which its `stats` tracer caused on every
  error message.
- `mixtape run --http` says why it cannot listen in a sentence, with a hint, for an address
  that is not this machine's, a name that does not resolve and an address family it does not
  support (no IPv6), as it did for a port in use; it was `[Errno 49] Can't assign requested
  address (while attempting to bind on address …)`. The `listen_failed` code and the exit
  status 1 are the same.
- `/openapi.json` has the version of mixtape, not `0.1.0`, and documents the error body the
  server sends (`detail`, `code`, `hint`, `errors` for an invalid value; 403, 404, 409, 422 and
  500) as one `ErrorBody` schema, instead of FastAPI's `HTTPValidationError`.
- The REST API reaches an element whose name has a `/` (`volume name=a/b`, sent as `a%2Fb`):
  `/api/elements/{el}` answered 404.
- A refused value with a NaN or an infinity in it is a 422 `invalid_value`, not a 500: the body
  has them as `null`. The arguments of a command and the options of a feature refuse NaN and
  infinities: a `seek` to `Infinity` was a 500.
- An ERROR from the pipeline no longer blocks the asyncio loop: the player sets the pipeline to
  NULL on a worker thread, not on the loop, where a streaming thread that hung froze it (3.1 s
  with `state_timeout=0.5`). The waits the error ends fail, and the `ElementError` event is
  published, once the NULL finished, or after `Player.state_timeout` with the player stuck:
  `play()` and the like raise `PlayerSetStateError` until it is not.
- A `play()` queued behind another change, such as the NULL an error queued, waits for its own
  change: a live sink's late PLAYING from before that change ended it, and `play()` returned
  with the pipeline still `PAUSED` on its way to `PLAYING`.
- The pauses and plays that the player does on BUFFERING and CLOCK_LOST messages run on that
  worker thread too, not on the loop.
- A player used again after its loop was closed without cancelling its tasks (`play_until_eos()`
  still waiting) works: the next EOS no longer raises `RuntimeError: Event loop is closed` and
  hangs `play_until_eos()`, and the pad-added relink handlers are not connected a second time.
- An `events(position=True)` poll that raises is logged once, instead of ending silently for
  good, and the next `events(position=True)` starts a new poll.
- `perf`'s own threads (names starting `mixtape-perf`: the log reader and the window writer) are
  left out of `thread.cpu`, and `process.cpu` subtracts what they used.
- A `perf` thread that was busy once and then went idle counts as 0 in the statistics of the
  run for its idle windows, though the chart does not draw it for them; those windows had no sample.
- With `GST_DEBUG_FILE` set, `perf` writes the debug lines that are not the tracers' to that
  file (`%p` is the pid, `-` is stdout), not to stderr; without it, to stderr as before. A
  `GST_DEBUG_FILE` with `%r` keeps GStreamer's default logger, which writes the tracer lines
  there as well.
- `perf` reads the tracer records of an element or a queue whose name has a comma or a quote,
  such as `queue name="a,b"`: they had no `element.latency`.
- A window or a leak checkpoint that raises is logged once, and `perf`, `leaks` and the window
  thread of `--mixtape-perf` go on with the next one instead of stopping for the rest of the run.
- A `perf` run removes the `summary.json` and `report.html` an earlier run left in its folder, so
  a run that does not finish shows none of an earlier one's.
- `perf` leaves no `mixtape-perf-*` folder in the temporary folder: each read of the
  `gst-plugins-rs` tracers' log goes to a temporary file it removes. A process killed during a
  read leaves its file, whose name has the process id, and `perf` removes those of processes that
  are gone. Remove the `mixtape-perf-*` folders that 0.8.0 left by hand.
- `perf` gives a window shorter than half the interval, such as the one a run ends with, no CPU
  use or rates: a few milliseconds of CPU looked large in it, and `perf compare` of two runs of
  the same code listed them as regressions.
- `POST /api/commands/NAME` of an unknown command answers 404 `Unknown command 'NAME'`, as the
  WebSocket does, instead of `Not Found`; the commands of an element added later, its action
  signals, now work over REST too.
- `perf` no longer warns that it has no record of the creation of elements it would have seen
  but whose lines the debug log lost.
- The CLI says it needs PyGObject only when `gi` or GStreamer is missing, not on any
  ImportError.
- The WebRTC example without a signalling server exits with an error instead of waiting.
- The docs say that the `perf` and `leaks` tracers are one per process: two players in one
  process each measure both pipelines with `perf`, and share the checkpoints of `leaks`.
- The API reference has one heading per object, without the repeated section headings, and its
  docstrings link the names they mention.
- The `perf` docs say that on a pipeline that pushes as fast as it can, the `gst-plugins-rs`
  tracers cost a lot of CPU, mostly system time, and the core tracers' records can outgrow the
  debug log, so `lost` is not 0.

## 0.8.0 (2026-11-17)

### Added
- `mixtape inspect --json` and `GET /api/model` have `features`, the names of the enabled
  features.
- `mixtape --version` prints the versions of mixtape, GStreamer, PyGObject and Python, with
  `not found` for what is missing, for a bug report.
- A target can be a file: `mixtape run path/to/file.py:Class`; its folder is put on `sys.path`.
- `GraphChanged` and `ModelChanged` events: the player follows the pipeline's shape as it runs
  (elements a decodebin adds, pads, links, caps) and publishes the new `graph()`, and the new
  `describe()` when the exposed elements change, at most every `Player.shape_interval` (0.1 s).
  The commands follow too: an element added later brings its action signals, one removed
  takes them.
- The HTTP page's graph, element sections and perf measures follow those changes without a
  reload, keeping open sections and values being typed. `WS /api/events` sends `graph` and
  `model` messages on a change.
- `perf` warns about an element added while it runs that was made before it set up the debug
  log, as its measures carry a tracer's index instead of its name.
- `--feature gst:NAME[,key=value…]` (or `features=["gst:NAME"]`) makes any GStreamer tracer a
  feature with no Python of its own: its options are the tracer's parameters, its readable
  properties are `gst:NAME.property` and its action signals are commands, `gst:NAME.signal`,
  with structure results as JSON. It refuses `leaks` and the tracers `perf` reads beside it.
- The action signals of exposed elements are commands, `element.signal` (`mux.split-now`),
  with the parameters `arg1`, `arg2`... when the model supports their types.
- A documentation site, https://shashi.to/mixtape/, built with MkDocs from `docs/`: the command
  line, writing an application, the HTTP API, measuring performance with a real-world recorder,
  a WebRTC client and two pipelines that talk to each other. Its code comes from runnable
  programs in `examples/`, and every command and snippet on it runs in the test suite. A command
  is shown with its output, and a program with what it prints in `# >` comments, which the tests
  check. Each pipeline is drawn as a graph, made from `Player.graph()` and checked against it by
  the tests. It has a Troubleshooting page, an install flow that starts from a Python with the
  GStreamer bindings, and links from each API name to the API reference. The development notes of
  the README moved to `CONTRIBUTING.md`.

### Changed
- The command line is built with Typer: a usage error prints `error: …`, the usage line of the
  command and a pointer to its `--help`, and exits 2. Options go anywhere, `-v` before and after
  the command still adds up. mixtape now depends on `typer` (`<0.30`), which brings `rich`,
  `shellingham` and `annotated-doc`.
- The command line's errors start in lower case (`error: could not set the pipeline…`), and
  say what to do next where they can.
- `mixtape perf compare --json` (and `compare.json` of `--mixtape-perf-baseline`): `added` and
  `removed` are lists of objects with the keys that name what changed (`{"test"}`,
  `{"test", "metric"}`, or `{"metric", "subject"}`) and not strings of `"metric  subject"`;
  `threshold` (a fraction) is now `threshold_percent`, as `--threshold` is given; the result has
  `base` and `new`, the folders as given.
- `--feature NAME,nope=1` says which options the feature has: `feature 'perf' has no option
  'nope'; its options: out (path), interval (number > 0)`.
- `mixtape run demo:Demo extra words` is refused, as a player class takes no description words;
  it was read as a description.
- The README is an overview with a quick start; the reference moved to the documentation site.
- `WS /api/events` opens with a `model` message, then `values` and `graph`: a client that
  expects `values` first must skip the `model` one.
- `Feature.name` is an instance attribute (a `gst:` feature has its own), and
  `Feature.own_tracers` names the tracers a feature reads itself.

### Fixed
- The property changes of an exposed element come under its new key when a namesake added
  later renames it (`q` becomes `a.q`); they kept the old one.
- A pipeline that links a sometimes pad with `!` (`decodebin ! queue`, also `decodebin3`,
  `uridecodebin`, `uridecodebin3`) plays again after a stop: the player links the new pad
  to the same peer. GStreamer's parser links the first pad only, so the second play
  stopped with "not-linked".

## 0.7.0 (2026-11-17)

The first release since 0.5.1 (0.6.0 was never released). The core is rewritten as one
subclassable asyncio `Player`, with a declarative model of what it exposes, a command line,
an HTTP control page and feature plugins, among them `perf`, which measures pipelines with
GStreamer's own tracers, in a player or in a pytest suite. This release breaks the API.

### Breaking
- Python 3.12 or later (was 3.6). PyGObject and GStreamer come from the system, not from PyPI;
  the one dependency is `pydantic` (2.11 or later). `attrs` and `beppu` are no longer used.
- `AsyncPlayer`, `BasePlayer` (`mixtape.base`) and `mixtape.players` are removed: use
  `mixtape.Player`, a plain class (no longer an `attrs` one). `from_description` is a sync
  classmethod that needs no running loop; `create` is removed.
- `set_state` is a coroutine, like `ready`, `pause` and `play`: a call without `await` does
  nothing. `stop(eos=False, timeout=5.0)` replaces `stop(send_eos=True, teardown=False)`, so a
  bare `stop()` no longer sends an EOS first (pass `eos=True`); clean up with `teardown()` or
  `async with player`. `send_eos(timeout=None)` waits for the EOS message and
  returns nothing. `__del__` is removed.
- `Player.events` is a method returning an async iterator of the `mixtape.events` dataclasses
  (`StateChanged`, `Eos`, `Error`, `Warning`, `PropertyChanged`, `Position`, `Message`).
  `PlayerEvents`, `States` and the `asyncio.Event` subclasses are removed, and so are the
  `on_*` bus handler methods: use `add_handler(message_type, callback)`.
- `Player.run(description_or_pipeline, timeout=None)` is a sync classmethod that plays until
  EOS and tears down; the `call_play`, `call_pause` and `call_stop` helpers are removed.
- `PlayerAlreadyConfigured` is removed. `PlayerDescriptionError` is new, and
  `PlayerPipelineError` carries `source`, `message`, `debug` and `gerror`.
- `mixtape.features` is now the package of feature plugins (below); the HTTP interface lives
  in `mixtape.interfaces.http`.

### Added
- **Player.** `setup()` attaches to the running loop, and every async method attaches lazily.
  `teardown()` is idempotent, safe after the loop closed, and the player can be used again.
  New: `play_until_eos`, `eos`, `seek`, `add_handler`, `call_soon_threadsafe`,
  `run_coroutine_threadsafe`, `mixtape.player.ensure_init`, the `pending`, `loop`, `error`,
  `sources`, `sinks`, `elements` and `enabled_features` properties, `get_elements_by_gtype`
  and `exposed_elements`, and the `description`, `state_timeout` and `position_interval`
  class attributes.
- **Errors.** `ModelError` and its subclasses `UnknownNameError`, `InvalidValueError`,
  `NotReadableError`, `NotWritableError`, `FeatureError` and `CommandError`.
- **Bus policy.** An error is stored in `error` (the first since the pipeline left NULL),
  logged and published, sets the pipeline to NULL and reaches the awaiting caller as
  `PlayerPipelineError`; a failed start ends in NULL too. Warnings are logged; clock loss,
  latency and buffering are handled as `gst-play` does.
- **State changes on a thread.** A hung streaming thread no longer freezes the loop: a change
  down to READY or NULL that takes longer than `state_timeout` (5 s) raises
  `PlayerSetStateError` naming the elements still changing, and the player refuses new changes
  until it finishes; `teardown` leaves such a pipeline as it is and keeps it for the life of
  the process. A new state change fails the waits it ends with `PlayerSetStateError`.
  `async with player` stops the pipeline before the teardown and raises when that stop fails.
- **Model.** `describe()` returns a pydantic model, with JSON Schema types, of the player's
  commands and properties and those of its named elements (all of them with
  `expose_all=True`): types, ranges and current values. Declare your own with `prop()` (an
  alias of an element property), `@prop` (a computed one) and `@command`; use them with
  `get`, `set` (validated and converted), `invoke` and `notify`. A changed property is
  published as `PropertyChanged`, and `events(position=True)` adds `Position` events.
  `graph()` returns the elements, the links between them and their caps.
- **Command line.** `mixtape run TARGET` (also `python -m mixtape run`) plays a pipeline
  description or a `module:Class` until EOS or an error, like `gst-launch-1.0 -e`, with
  `--set PATH=VALUE`, `--feature` and `--expose-all`. Ctrl-C sends EOS, a second one stops, a
  third kills. It exits 0 on EOS, 1 on an error or a pipeline that cannot stop, 2 on bad
  usage and 130 after a second Ctrl-C. On macOS, video windows appear. `-v` and `-vv` log
  more, and `--version` prints the version. `mixtape inspect TARGET [--json]` prints the model
  without playing.
- **HTTP.** With the `http` extra (FastAPI and uvicorn, on the player's own loop),
  `mixtape run --http [HOST:]PORT` serves a control page generated from the model (transport
  and position, a form per command, a live control per property, the pipeline graph), a REST
  API (`/api/model`, `/api/graph`, `/api/commands/<name>`, `/api/elements/<element>`,
  `/api/properties`), `WS /api/events` and the OpenAPI at `/docs`. It binds to 127.0.0.1 and
  checks `Host` and `Origin`; there is no authentication. In code:
  `async with mixtape.interfaces.http.serve(player, host, port)`.
- **Feature plugins.** Subclass `mixtape.Feature` to add commands and live properties
  (`name.x`) to a player, with the GStreamer elements or tracers it `requires`, options
  validated from `__init__`, and the hooks `prepare`
  (before `Gst.init`), `initialised`, `check`, `attach` and `detach`. Enable one with the
  `features` class attribute, `features=` or `--feature name,key=value`; packages register
  their own under the `mixtape.features` entry point. Three are built in:
  - `leaks` counts the GStreamer objects alive by type from the core `leaks` tracer
    (`leaks.alive`, `leaks.checkpoint`, `leaks.reset`) and warns about those still alive once
    the pipeline is in NULL.
  - `tracers` runs GStreamer tracers, core or gst-plugins-rs, named in the syntax of
    `GST_TRACERS`, and logs them at `GST_TRACER:7`. The environment's `GST_TRACERS` and
    `GST_DEBUG` win, with a warning.
  - `perf` measures element and pipeline latency, the buffers, bitrate and interval of each
    pad, push time and lateness, queue levels and fill, and process and per-thread CPU, from
    the core tracers and, when installed, the gst-plugins-rs ones. It reads them from
    GStreamer's ring buffer logger, so no Python runs on a streaming thread. It publishes
    `perf.summary` every window, shows it live on the `--http` page (on the graph and in uPlot
    charts), and with `out=DIR` writes the samples, a CSV per metric, `summary.json` and a
    `report.html` that works offline.
- **pytest plugin.** `pytest --mixtape-perf DIR` measures every test of a GStreamer suite,
  whether it uses a `Player` or `Gst.parse_launch`: a report per test, a session
  `index.json` and `index.html`, and JUnit properties. A budget,
  `@pytest.mark.perf(pipeline_latency_p95="20ms", ...)`, fails a test over its limit, and
  `--mixtape-perf-baseline BASE` fails a session that got slower than an earlier one.
- **`mixtape perf compare BASE NEW`** compares two sessions or two runs: a p95 or max that grew
  by more than `--threshold` percent (default 50) and by more than a floor of its unit is a
  regression, and it exits 1. `--json` prints the comparison as JSON.

### Fixed
- A state wait could be satisfied by a stale state (play, stop, play).
- Pipeline errors went to the loop's exception handler and never reached callers.
- Building a player raised on Python 3.14+ outside a running loop.

### Project
- Packaging moved to `pyproject.toml` (PEP 621, hatchling), managed by uv. The wheel ships
  `py.typed` and uPlot 1.6.32 (MIT) in `mixtape/vendor/uplot`.
- Checks are ruff, mypy and pytest, run by `scripts/check`. CI moved from Travis to GitHub
  Actions (Ubuntu 24.04, Python 3.12, PyGObject 3.48), and a Docker image runs the same.
- A GitHub release gets the wheel and sdist, with build provenance attestations
  (`gh attestation verify <file> --repo ashwoods/mixtape`).

## 0.5.1 (2020-07-18)
- Remove pygobject-stubs as test dependency

## 0.5.0 (2020-07-14)
- Added typing
- Simplified event handling (Precursor for plugin based handling)
- Removed Bus wrapper
- Added basic error handling 

## 0.4.0 (2020-02-24)

- Refactored asyncplayer to use co-routines by default
- Using async bus-based events for asyncio state change 
