# Changing the pipeline live

A player can change its pipeline while it plays: put an element in, take one out, swap one for
another, add a branch to a tee and take it off again. Each of these is a built-in command, so
it is the same call from Python, from `mixtape call` and over HTTP, and each is recorded in the
player's history, so that `undo` and `redo` step back and forth through it. The property sets
are recorded in the same history.

This page teaches the five commands and the history, then explains how a playing pipeline can
be changed without stopping it. It assumes a [`Player`](reference.md#mixtape.Player), as
[Writing an application](library.md) builds it, and the [model](concepts.md#the-model) that its
interfaces read.

## Put an element in { #insert }

[`insert(element, after)`](reference.md#mixtape.Player.insert) puts a chain of elements, in
`gst-launch-1.0` syntax, after an element of the pipeline. It returns the keys of the elements
it put in, which are their names. `undo` takes them out again and `redo` puts them back, with
the names and the property values they had.

This program plays a tone and puts an amplifier after the volume. The graph is the pipeline once
the amplifier is in:

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 20, "rankSpacing": 24, "subGraphTitleMargin": {"top": 4, "bottom": 12}}}}%%
flowchart LR
  %% insert
  p0n0["<b>src</b><br>audiotestsrc"]
  p0n1["<b>vol</b><br>volume"]
  p0n2["<b>amp</b><br>audioamplify"]
  p0n3["<b>sink</b><br>fakesink"]
  p0n0 --> p0n1
  p0n1 --> p0n2
  p0n2 --> p0n3
```

```python
--8<-- "examples/live_edit.py:edit"
```

The `set` of `amp.amplification` is a change of its own: the first `undo` sets it back to 2.0,
the second takes the amplifier out, and `redo` puts it back with the value it had when it was
put in. The history after that has the insert and the set, and `position` is 1: the insert is
applied, and the set is undone.

`after` is an element's key. An element with several src pads, such as a tee with two branches,
needs the pad too: `after="t:src_1"`.

## The five commands { #commands }

| Command | Arguments | What it does | Its undo |
|---------|-----------|--------------|----------|
| [`insert`](reference.md#mixtape.Player.insert) | `element`, `after` | puts a chain of elements after `after`, between it and what it was linked to | takes them out |
| [`remove`](reference.md#mixtape.Player.remove) | `element` | takes an element out, and links what was before it to what was after | puts it back |
| [`replace`](reference.md#mixtape.Player.replace) | `element`, `by` | takes an element out and puts a chain in its place, which may reuse its name: `replace("enc", by="x264enc name=enc")` | puts the first back |
| [`branch`](reference.md#mixtape.Player.branch) | `tee`, `element` | links a chain that ends in a sink to a new pad of a tee | takes the branch off |
| [`prune`](reference.md#mixtape.Player.prune) | `element` | takes a branch off a tee, from the element on that is linked to it | links the branch again |

`insert`, `remove` and `replace` work on elements with one input and one output, and `branch`
takes any chain that ends in a sink. `insert`, `replace` and `branch` return the keys of the
elements they put in, and the others return nothing. A new element gets the name you give it with
`name=`, or one that GStreamer makes, such as `volume0`.

## Branch a tee { #branch }

A tee copies a stream to as many branches as you link to it, so a branch is the way to start
recording, or to look at a stream, without touching what plays. This program records a
tone to a file for half a second, and takes the branch off. The graph is the pipeline while the
branch is on:

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 20, "rankSpacing": 24, "subGraphTitleMargin": {"top": 4, "bottom": 12}}}}%%
flowchart LR
  %% branch
  p0n0["<b>src</b><br>audiotestsrc"]
  p0n1["<b>t</b><br>tee"]
  p0n2["<b>q</b><br>queue"]
  p0n3["<b>sink</b><br>fakesink"]
  p0n4["<b>rq</b><br>queue"]
  p0n5["<b>enc</b><br>wavenc"]
  p0n6["<b>rec</b><br>filesink"]
  p0n0 --> p0n1
  p0n1 --> p0n2
  p0n1 --> p0n4
  p0n2 --> p0n3
  p0n4 --> p0n5
  p0n5 --> p0n6
```

```python
--8<-- "examples/live_tee.py:tee"
```

`prune` sends an EOS into the branch before it takes it off, and the EOS goes on to the sink,
so `wavenc` writes the header of its file and `filesink` closes it: the file plays. The same
holds for any muxer. The history ends with the four changes, each with a label that says what it
was.

## What is refused { #refused }

A change is checked before anything changes, and a change that fails leaves the pipeline and its
history as they were, except a drain that does not end (see [how](#how)):

```python
--8<-- "examples/live_refused.py:refused"
```

These are refused:

- a chain that does not parse, or has no one input and one output (for `insert` and `replace`),
  or does not end in a sink (for `branch`): an `InvalidValueError`, or 422 over HTTP;
- an element that is not in the pipeline, or not exposed as a [key](concepts.md#only-named-elements-are-exposed):
  an `UnknownNameError`, or 404;
- a name that the pipeline has already (a `replace` may reuse the name of the element it
  replaces), an element that does not have one input and one output, an element that a
  [`prop`](library.md#subclass-player) aliases, an `after` that has several src pads, a chain
  that cannot link to the elements next to it, and a `prune` of an element that is not on a
  tee: a [`CommandError`](reference.md#mixtape.exceptions.CommandError), or 409;
- **any change while the pipeline is paused**, and any change while another is under way
  ("Another change is under way"): a `CommandError` too.

A chain that cannot link to its neighbours is refused before anything changes, for `insert`,
`remove`, `replace` and `branch` alike. An `insert` of a chain that does not accept the caps
that flow now is a case of its own: see [how a playing pipeline is changed](#how).

A change is made while the pipeline plays, or while it is stopped (NULL or READY), at its EOS or
after an error: there it links the pads at once. The message "Change the pipeline while it plays
or is stopped, not while it is paused" is also what a pipeline that is changing state gets.

[`player.unavailable()`](reference.md#mixtape.Player.unavailable) says so before you try: the
five commands are in it, with the reason, while the pipeline is paused or changing state. So
are `undo` and `redo` when the change they would step through is a topology change, as the same
refusals hold for them.

A sink that you add takes a moment to preroll, and the pipeline reports PAUSED until it does:
a change made at once after a `branch` can be refused as paused. Wait for the state to be
`playing`, or for the `StateChanged` event, before the next.

## A command of your own { #own-command }

The five commands are methods of `Player`, so a command of your own can call them. This `Studio`
plays a test card, which a tee sends to a screen and to a thumbnail, and a tone. Its `show`
sets the pattern, and its `mirror` puts a `videoflip` in after the camera, or takes it out.
[Subclass Player](library.md#subclass-player) explains `prop` and `command`. The graph is the
pipeline as it starts, with no flip:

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

```python
--8<-- "examples/studio.py:player"
```

`mirror` reads the graph to know whether the flip is there, so a second `mirror(on=True)`
changes nothing. The flip is a change of the history like any other, and `undo` takes it out.
This program mirrors the picture, sets a pattern and undoes both, and then pauses the pipeline:

```python
--8<-- "examples/studio.py:main"
```

The `insert` and `remove` that `mirror` calls refuse a paused pipeline, and so `mirror` fails
with their `CommandError`. `mirror` has no check of its own, so
[`unavailable()`](reference.md#mixtape.Player.unavailable) does not list it while the pipeline is paused. Give it a `when=`
check to say so: [Commands that cannot run](library.md#commands-that-cannot-run).

Over HTTP a command of your own is a route like the built-in ones, and `mixtape call` runs it.
The server plays the pipeline of the `Studio`, which you can see on the
[control page](http.md#the-control-page):

```console
$ rm -f /tmp/ready
$ mixtape run --http 8047 --json examples/studio.py:Studio > /tmp/ready 2>/dev/null &
$ until [ -s /tmp/ready ] || ! kill -0 $!; do sleep 0.2; done
$ until [ "$(mixtape get 8047 state)" = playing ]; do sleep 0.2; done
$ mixtape call 8047 | grep -E 'show|mirror'
$ mixtape call 8047 mirror
$ mixtape call 8047 show pattern=snow
$ curl -s 127.0.0.1:8047/api/history | grep -o '"label":"[^"]*"'
$ mixtape call 8047 mirror on:=false
$ curl -s 127.0.0.1:8047/api/history | grep -o '"label":"[^"]*"'
$ kill -INT $!; wait
  show(pattern: smpte|ball|snow = smpte)                  Show a test pattern.
  mirror(on: boolean = true)                              Mirror the picture: put a videoflip in after the camera, or take it out.
true
"snow"
"label":"insert flip after cam"
"label":"set pattern"
false
"label":"insert flip after cam"
"label":"set pattern"
"label":"remove flip"
```

A command prints its result as JSON: `mirror` returns its `on`, and `show` the pattern.
`on:=false` passes the JSON value `false`: see
[From the command line and HTTP](#cli-http). The `remove` is a change of its own, so the history keeps the insert and the set, and ends with the
removal.

## From the command line and HTTP { #cli-http }

The commands are in the model like every command, so
[`mixtape call`](cli.md#client) runs them on a server that `mixtape run --http` serves. Its
`k=v` arguments are strings and `k:=JSON` are JSON values. A set of a property and `undo`
are in the same history:

```console
$ rm -f /tmp/ready
$ mixtape run --http 8047 --json "audiotestsrc is-live=true ! volume name=vol ! fakesink name=sink" > /tmp/ready 2>/dev/null &
$ until [ -s /tmp/ready ] || ! kill -0 $!; do sleep 0.2; done
$ mixtape call 8047 insert "element=audioamplify name=amp amplification=2" after=vol
$ mixtape set 8047 amp.amplification=4
$ mixtape call 8047 undo
$ mixtape call 8047 undo
$ mixtape call 8047 undo; echo "exit status $?"
$ kill -INT $!; wait
["amp"]
"set amp.amplification"
"insert amp after vol"
error: Nothing to undo
exit status 1
```

The other four are called the same way. This pipeline has a tee. The graph shows it with the
branch `rq ! tap`, which `branch` links to the tee and `prune` takes off again:

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 20, "rankSpacing": 24, "subGraphTitleMargin": {"top": 4, "bottom": 12}}}}%%
flowchart LR
  %% cli-branch
  p0n0["audiotestsrc"]
  p0n1["<b>t</b><br>tee"]
  p0n2["<b>q</b><br>queue"]
  p0n3["<b>sink</b><br>fakesink"]
  p0n4["<b>rq</b><br>queue"]
  p0n5["<b>tap</b><br>fakesink"]
  p0n0 --> p0n1
  p0n1 --> p0n2
  p0n1 --> p0n4
  p0n2 --> p0n3
  p0n4 --> p0n5
```

A new sink takes a moment to preroll, so the commands wait for the state to be `playing` before
the `prune`, as [What is refused](#refused) says. `replace` puts a queue of another size in the
place of `q`, and `remove` takes it out. The history has each change, with the label that its
command made:

```console
$ rm -f /tmp/ready
$ mixtape run --http 8047 --json "audiotestsrc is-live=true ! tee name=t ! queue name=q ! fakesink name=sink" > /tmp/ready 2>/dev/null &
$ until [ -s /tmp/ready ] || ! kill -0 $!; do sleep 0.2; done
$ until [ "$(mixtape get 8047 state)" = playing ]; do sleep 0.2; done
$ mixtape call 8047 branch tee=t "element=queue name=rq ! fakesink name=tap"
$ until [ "$(mixtape get 8047 state)" = playing ]; do sleep 0.2; done
$ mixtape call 8047 prune element=rq
$ mixtape call 8047 replace element=q "by=queue name=q2 max-size-buffers=5"
$ mixtape call 8047 remove element=q2
$ curl -s 127.0.0.1:8047/api/history | grep -o '"label":"[^"]*"'
$ kill -INT $!; wait
["rq", "tap"]
["q2"]
"label":"branch t: rq ! tap"
"label":"prune rq"
"label":"replace q by q2"
"label":"remove q2"
```

`branch` and `replace` print the names of the elements they made; `prune` and `remove` print
nothing.

`POST /api/commands/NAME` takes the arguments as a JSON object, and `GET /api/history` returns
the [history](#history). Here an insert is undone, a second `undo` finds nothing to undo, and an
insert while the pipeline is paused is refused with 409:

```console
$ rm -f /tmp/ready
$ mixtape run --http 8047 --json "audiotestsrc is-live=true ! volume name=vol ! fakesink name=sink" > /tmp/ready 2>/dev/null &
$ until [ -s /tmp/ready ] || ! kill -0 $!; do sleep 0.2; done
$ curl -s -X POST 127.0.0.1:8047/api/commands/insert -d '{"element": "audioamplify name=amp", "after": "vol"}'; echo
$ curl -s 127.0.0.1:8047/api/history; echo
$ curl -s -X POST 127.0.0.1:8047/api/commands/undo; echo
$ curl -s -X POST 127.0.0.1:8047/api/commands/undo -w ' %{http_code}\n'
$ curl -s -X POST 127.0.0.1:8047/api/commands/pause; echo
$ curl -s -X POST 127.0.0.1:8047/api/commands/insert -d '{"element": "audioamplify name=amp", "after": "vol"}' -w ' %{http_code}\n'
$ kill -INT $!; wait
{"result":["amp"]}
{"changes":[{"label":"insert amp after vol","origin":null,"bin":null,"upstream":{"element":"vol","pad":"src"},"downstream":{"element":"sink","pad":"sink"},"elements":[{"factory":"audioamplify","name":"amp","properties":{},"sink_pad":"sink","src_pad":"src"}],"kind":"insert"}],"position":1}
{"result":"insert amp after vol"}
{"detail":"Nothing to undo","code":"command_failed","hint":null} 409
{"result":null}
{"detail":"Change the pipeline while it plays or is stopped, not while it is paused","code":"command_failed","hint":null} 409
```

The [control page](http.md#the-control-page) disables the commands that cannot run, with the
reason, and runs these commands on its graph, with *Undo* and *Redo* in the graph's header.
Here the page of the [`Studio`](#own-command) has just run `insert amp after vol`, and
*Undo insert amp after vol* is in the header. The form to insert another element is open on the
link from `vol` to `amp`, with an audio capsfilter as a *Try* chip to click:

![The graph of the Studio's control page after "insert amp after vol": the header says "Undo insert amp after vol", and the form "Insert between vol and amp" is open on the link from vol to amp, with a capsfilter as a Try chip](images/graph-edit.png)

`GET /api/graph` gives each node its `edits`, the commands from this page that its pads and
links allow on it, and the page draws a control only where one applies.

### A branch you can see { #see-branch }

A branch that ends in a [`mixtapesink`](preview.md) shows on the page, as a tile. This
`StudioPreview` is the `Studio` with `mixtapesink` for its screen and its thumbnail, and the tone
plays on the screen's sound:

```python
--8<-- "examples/studio_preview.py:player"
```

The server plays it, and `branch` links a third chain to the tee `t`: the same picture, with its
colour taken out. The command prints the keys of the elements that it put in:

```console
$ rm -f /tmp/ready
$ mixtape run --http 8047 --json examples/studio_preview.py:StudioPreview > /tmp/ready 2>/dev/null &
$ until [ -s /tmp/ready ] || ! kill -0 $!; do sleep 0.2; done
$ until [ "$(mixtape get 8047 state)" = playing ]; do sleep 0.2; done
$ mixtape call 8047 branch tee=t "element=queue ! videobalance saturation=0 ! mixtapesink name=grey"
$ kill -INT $!; wait
["queue2", "videobalance0", "grey"]
```

In the page, `grey` is a third sink in the graph and a third tile in the Preview strip, next to
the two in colour, and the graph's *Undo* names the branch. *Undo* takes the branch and its tile
off again:

![The graph and the Preview strip of the StudioPreview after the branch: a third branch from the tee t, through queue2 and videobalance0, into the mixtapesink grey, a grey tile in the strip next to the colour tiles of screen and thumb, and "Undo branch t: queue ! videobalance ! g…" in the graph's header](images/live-branch.png)

`mixtapesink` is optional: it is the `sink` extra of mixtape, and [Watch a pipeline in the
browser](preview.md#install) installs it.

## How a playing pipeline is changed { #how }

Elements cannot be linked or unlinked while data flows through them. In NULL or READY, and at the
EOS or after an error, nothing flows and the player links the pads at once. While the pipeline
plays, it changes them in
[pad probes](https://gstreamer.freedesktop.org/documentation/additional/design/probes.html):
callbacks that GStreamer calls on the streaming thread, when a pad is idle or blocked. The
callback only links and starts elements. The player's loop waits for it, and stops and removes
the elements that are taken out.

- **`insert`** puts a probe on the src pad that the chain goes after, and links when the pad is
  idle: when no buffer is passing it.
- **`remove`, `replace` and `prune`** take elements out. The data is held at the pad before them,
  and an EOS is sent into them, so that what they hold is not lost: a queue passes on what it
  holds. When the EOS comes out at their end, they are unlinked and the data
  goes on. The EOS does not go further, as the pipeline is not at its end, except where the
  elements taken out end in a sink: a pruned branch's sink gets it.

When what the pad links to after a change does not accept the caps that flow now, but upstream
can produce some that it accepts, the data is held back until upstream switches to them. If
upstream has not switched within `edit_timeout`, the change is put back and refused, and the
pipeline is as it was.

Both wait for up to [`Player.edit_timeout`](reference.md#mixtape.Player.edit_timeout) seconds,
5 by default. An `insert` that finds no pause in that time is refused ("No pause in the data
within 5 s") and changes nothing. Elements that do not drain in that time are switched out
anyway, with a warning in the log, once their last pad pauses; if it does not pause within the
time either, the change is refused ("did not drain or pause within 5 s"), but the elements were
sent an EOS and may no longer pass data. A subclass sets `edit_timeout` as a class attribute.

## History: undo and redo { #history }

[`Player.history`](reference.md#mixtape.Player.history) is a plain-data snapshot of the changes
the player recorded, the oldest first, and the `position` up to which they are applied: `undo`
steps it back by one, and `redo` forward by one. A new change drops the changes that were
undone. It is the same data in each interface:

| Where | What |
|-------|------|
| `player.history` | a `HistorySpec` with `changes` and `position` |
| `GET /api/history` | the same, as JSON |
| the `history` message of `WS /api/events` | sent when the socket opens, and when a change is recorded, merged, undone or redone, with the new history |
| `mixtape run --events jsonl` | the same message, as a line |
| the [`HistoryChanged`](reference.md#mixtape.events.HistoryChanged) event | each time the history changes, with the new `history` |

A change has a `kind`: `set` for a property, and `insert`, `remove`, `replace`, `branch` and
`prune` for the topology. All have a `label`, such as `insert amp after vol`, and an `origin`.
A topology change also has the elements as plain data, with their factory, name and properties,
and the pads they were linked to: that is how `undo` and `redo` rebuild them.

This program shows the rules of recording, one at a time:

```python
--8<-- "examples/live_history.py:history"
```

- **A set merges.** `Player.set` records a readable property that changed. A set of the same
  path and origin as the last change, less than 2 seconds after the set before it, merges into
  that change, so that a slider that is dragged is one change. One that goes back to the value
  from before the change removes it.
- **`record=False`** keeps a set out of the history.
- **The origin** says who made a change. It is `None` by default, and the context variable
  `mixtape.player.history.origin` sets it for what the code in its context does, including
  the tasks it starts. [`Player.revert(origin)`](reference.md#mixtape.Player.revert) undoes the
  applied changes of one origin, the last first, and removes them from the history, along with
  the undone ones; the changes of others stay. It returns `{"label"}` for each, with an
  `"error"` for one that could not be undone, which stays in the history. The assistant uses
  it.
- **The history keeps 100 changes.** The oldest go first.

A change that fails when it is undone or redone stays where it was, and `undo` raises a
`CommandError`. With nothing to undo or redo, `undo` and `redo` cannot run ("Nothing to undo",
"Nothing to redo"). These are in [`unavailable()`](library.md#commands-that-cannot-run) too.

Some changes are not recorded: `mixtape run --set`, which sets the values where the player
starts, and a [`perf.trial`](perf.md#trial) that puts its values back (`keep` is false). A trial
that keeps them is recorded, one change for each property it set.

The history is gone when the process ends. [The next section](#persist) keeps it in a file.

## Keep the changes across restarts { #persist }

A crash of a plugin kills the process, and with it the changes you made while it played: the
volume you set, the branch you added. [`await player.persist(path)`](reference.md#mixtape.Player.persist)
and `mixtape run --edits FILE` keep the changes in a file, a moment after each one, and make
them again when a player starts with the same file.

This program makes two changes in a player and lets it go, as a crash would. A second player of
the same pipeline reads the file, and makes them again:

```python
--8<-- "examples/live_persist.py:persist"
```

`persist` returns `{"label"}` for each change it made again, in order. Call it in NULL or READY,
before any change, as `async with` leaves the player: after that, an
[`EditsError`](reference.md#mixtape.exceptions.EditsError) says so.

### From the command line { #persist-cli }

`mixtape run --edits FILE` does the same. Here a run is killed with `SIGKILL`, which gives it no
chance to clean up, and started again with the same command. The second run says what it made
again, and its history has both changes, applied:

```console
$ rm -f /tmp/edits.json /tmp/run.log
$ mixtape run --http 8047 --edits /tmp/edits.json "audiotestsrc is-live=true ! volume name=vol ! fakesink name=sink" 2> /tmp/run.log &
$ until grep -qs Serving /tmp/run.log || ! kill -0 $!; do sleep 0.2; done
$ mixtape call 8047 insert "element=audioamplify name=amp amplification=2" after=vol
$ mixtape set 8047 amp.amplification=4
$ sleep 1; kill -KILL $!; wait $! 2>/dev/null; rm /tmp/run.log
$ mixtape run --http 8047 --edits /tmp/edits.json "audiotestsrc is-live=true ! volume name=vol ! fakesink name=sink" 2> /tmp/run.log &
$ until grep -qs Serving /tmp/run.log || ! kill -0 $!; do sleep 0.2; done
$ cat /tmp/run.log
$ curl -s 127.0.0.1:8047/api/history | grep -o '"label":"[^"]*"'
$ mixtape get 8047 amp.amplification
$ kill -INT $!; wait
["amp"]
Made 2 saved changes again
Serving on http://127.0.0.1:8047
"label":"insert amp after vol"
"label":"set amp.amplification"
4.0
```

The notice is on stderr, for a person: with `--json` it is not printed. Both changes are applied
in the history, so `undo` goes on from there.

### What the file keeps { #persist-file }

The file is the player's applied changes, as JSON
([`EditsSpec`](reference.md#mixtape.spec.EditsSpec)), and the pipeline description they apply to:

- the property sets of the [history](#history), and the five [commands](#commands) that change
  the topology. A `record=False` set and `mixtape run --set` are not in the history, so they are
  not in the file;
- the names exposed, with the `expose` command or the player's `expose=`;
- not the changes that were undone;
- in `base`, the changes that the history's 100 no longer holds. They are made again first, and
  undo does not reach them, as before the restart.

The file is saved 0.2 s after a change, with the changes that came meanwhile, so a slider that is
dragged is one write. It is written whole to `FILE.tmp` and renamed over `FILE`: a crash during a
save leaves the file as it was, and a crash within the 0.2 s loses that change. A teardown saves
at once.

Only the owner can read it (mode 0600). Values are saved as they are, including a stream key, or
a password in a URI, that you set live: `GET /api/history` shows them already. Treat the file as
a secret.

One player at a time keeps a file. A lock on `FILE.lock`, beside it, says so, and a second
player gets an `EditsError`, "Another player keeps its changes in FILE". The lock goes with the
process; the empty file stays.

### What is made again { #persist-restore }

When `FILE` exists, `persist` makes its changes again in order, while the pipeline is stopped, and
the player records them: `undo` steps back through them. With `mixtape run`, they come after
`--set`, so a change made live wins over a `--set` of the same property.

A change that fails, and those after it, wait until the pipeline first plays, and are tried
once more. A set of an element that a `decodebin` makes as it starts can only be made then. One
that fails again is dropped with a warning, along with those after it. A change is tried when
the pipeline plays and no other change is under way: one refused for the moment, while it is
paused or another runs, waits. `persist` returns an `"error"` for each that waits, and
`mixtape run` says so: `Made 2 saved changes again, 1 wait for the pipeline to play`.

While they wait, the file keeps the waiting changes. While one is tried, it leaves it and those
after it out, and puts back each one that is made: a change that crashes the process when it is
tried counts as failing again, and is lost with those after it. The next start does not make
it, and crash, again.

### What does not come back { #persist-not }

The file is configuration, not execution. The buffers, a live stream, the state of an encoder and
the play position start fresh, as in any new run. Two things follow that you may not expect:

- a `branch` that ends in `filesink location=X` opens `X` again, and truncates it when the
  pipeline plays: the file of the run that crashed is gone. Branch to a new name each run, or
  copy it first;
- `--feature perf,out=DIR` replaces the results that the previous run left in `DIR`. Give each
  run its own `DIR` to keep the crashed run's.

### A file for another pipeline { #persist-refused }

The changes apply to the pipeline they were made in, so the file records its description, and a
player with another one refuses the file with an `EditsError`, `edits_error` in
[`--json`](cli.md#json-errors), and exit status 2. The file is left as it is:

```console
$ rm -f /tmp/edits.json
$ mixtape run --edits /tmp/edits.json "audiotestsrc num-buffers=3 ! fakesink"
$ mixtape run --edits /tmp/edits.json "audiotestsrc num-buffers=5 ! fakesink"; echo "exit status $?"
error: /tmp/edits.json has the changes of another pipeline, 'audiotestsrc num-buffers=3 ! fakesink', not 'audiotestsrc num-buffers=5 ! fakesink': delete it to start again, or keep these changes in another file
exit status 2
```

The descriptions must be the same string, so a change to the pipeline in your service needs a
new file, or the old one deleted. A file that is not one of `persist`'s, or cannot be read, is
refused the same way.

### Restart it after a crash { #persist-supervisor }

mixtape does not restart itself. That is the job of a supervisor, the program that starts it and
starts it again when it dies: systemd on Linux, launchd on macOS.

The service has to restart after a crash, a signal such as `SIGSEGV`, and not after an exit
status. Without `--http`, a pipeline error exits 1, and a change that breaks the pipeline would
be made again at every start and break it again: a loop. With `--http`, the server stays up
after an error, so you can fix it from the page. If a saved change crashes the process at every
start, delete the file to start from the description again. With systemd, `Restart=on-abnormal` is that, and
`RestartPreventExitStatus=2` keeps the refusal above from restarting if you change `Restart` to
`on-failure` or `always`. `StateDirectory=mixtape` makes `/var/lib/mixtape` for the file. Save
it as `/etc/systemd/system/mixtape.service`, and start it with `systemctl enable --now mixtape`:

```ini
--8<-- "examples/supervisor/mixtape.service"
```

With launchd, `KeepAlive` with `Crashed` true restarts the job when it exits because of a signal
that is typically a crash, such as `SIGSEGV`, and not otherwise. Make the folder of the file
first (`mkdir -p /usr/local/var/mixtape`), save this as
`~/Library/LaunchAgents/com.example.mixtape.plist`, and load it with
`launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.example.mixtape.plist`:

```xml
--8<-- "examples/supervisor/com.example.mixtape.plist"
```

## The assistant { #assistant }

The [assistant](assistant.md) can run these commands. It asks first: every command that is not
`play`, `pause`, `expose` or `perf.trial` waits for your approval on the page, and these five,
`undo` and `redo` are among them. What it changes is recorded with the origin `assistant`, and
the Undo button of its chat is `Player.revert("assistant")`: it undoes the assistant's changes
and leaves yours, unlike the *Undo* in the graph's header, which steps back one change,
whoever made it. The `undone` message lists each as `{"label"[, "error"]}`. When you have
changed the same element since, its Undo keeps that change of the assistant and reports it as
kept. You can also undo them one by one with `undo`, as any other change, whoever made them.
