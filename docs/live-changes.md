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
reason, and shows the same history. It edits the graph: a **+** on a link inserts there, and an
element's *Replace*, *Remove*, *+ Branch* and *Prune* tags run the other commands, with *Undo*
and *Redo* in the graph's header. `GET /api/graph` gives each node its `edits`, the commands
from this page that its pads and links allow on it, and the page draws a control only where one
applies. A paused pipeline refuses them all, which `unavailable` says.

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

## The assistant { #assistant }

The [assistant](assistant.md) can run these commands. It asks first: every command that is not
`play`, `pause`, `expose` or `perf.trial` waits for your approval on the page, and these five,
`undo` and `redo` are among them. What it changes is recorded with the origin `assistant`, and
the Undo button of its chat is `Player.revert("assistant")`: it undoes the assistant's changes
and leaves yours, unlike the *Undo* in the graph's header, which steps back one change,
whoever made it. The `undone` message lists each as `{"label"[, "error"]}`. When you have
changed the same element since, its Undo keeps that change of the assistant and reports it as
kept. You can also undo them one by one with `undo`, as any other change, whoever made them.
