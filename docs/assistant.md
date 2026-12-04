# The assistant

`mixtape run --http PORT --assistant NAME` adds a chat to the [control page](http.md#the-control-page):
an LLM agent that reads the running pipeline, measures a change on it and sets properties when
you ask, and asks you before it does anything else. It is for debugging a live pipeline with
questions such as "why is the queue full?" and "does a bigger queue lower the latency?".

It needs the `assistant` extra, which brings the [`http` extra](http.md) with it, and an API key
for the model's provider [in the environment](#key):

```console
$ uv pip install 'mixtape[assistant]'
```

## Start it { #start }

`NAME` is a provider, `anthropic` or `openai`, for mixtape's default model of it; or a
[pydanticAI model name](https://pydantic.dev/docs/ai/models/overview/), the provider, a colon and
the model, such as `anthropic:claude-sonnet-5-5`. [Models and keys](#models) has the rest: `auto`,
the key and the errors. The key is the one the provider's own tools read, `ANTHROPIC_API_KEY` or
`OPENAI_API_KEY`, or `MIXTAPE_ASSISTANT_KEY`. This pipeline has the `perf` feature on, which
`perf.trial` [below](#perf-trial) needs:

```console
$ export ANTHROPIC_API_KEY=sk-ant-...
$ mixtape run --http 8047 --assistant anthropic --feature perf \
    "audiotestsrc is-live=true ! queue name=q ! volume name=vol ! fakesink"
```

It prints `Serving on http://127.0.0.1:8047` and then `Assistant: anthropic:claude-sonnet-5-5`.
Open the address: the page has a chat beside the pipeline view. With `--json`, the line that
[announces the URL](cli.md#http-ready) also has the model, as `"assistant"`.

The model name `test` is pydanticAI's own test model. It needs no key and no network, and it
does not debug anything: it calls each tool once with made-up arguments and answers with what
they returned. Use it to see the page and the tools work. This run stops itself after two
seconds:

```console
$ mixtape run --http 8047 --assistant test --timeout 2 "videotestsrc is-live=true ! fakesink"; echo "exit status $?"
Serving on http://127.0.0.1:8047
Assistant: test
Timeout: stopping (EOS)…
exit status 124
```

## What it does on its own, and what it asks { #permissions }

The assistant works through two tools, [`api`](#api) and [`logs`](#logs). A call that changes
the pipeline's state or behaviour is either free or waits for your answer on the page:

| What the assistant wants | It |
|---|---|
| Read: `GET` of the model, the graph, the properties of the player and of an element, and `/openapi.json` | does it |
| Set properties of an element or of the player, with `PATCH` | does it, and [records it](#undo) |
| Run `play`, `pause`, [`expose`](concepts.md#only-named-elements-are-exposed) or [`perf.trial`](#perf-trial) | does it |
| Run `play` when the stream [ended](concepts.md#the-model) (`ended` is `true`): it plays the stream again from the start, and a `filesink` writes its file again | asks you |
| Run any other command: `stop`, `eos`, `seek`, [`undo` and `redo`, `insert`, `remove`, `replace`, `branch` and `prune`](live-changes.md), those of your player class and those that features add | asks you |
| Read the logs | does it |
| Raise GStreamer's debug level above INFO for a category | asks you |
| Call any other route of the API | is refused: the tool does not make the call |

A card on the page says what it asks to do, with the command and its arguments, and has a
button to approve and one to deny. A denial goes back to the model as the result of the call, and it is
told to respect it. The free commands are those four, `play`, `pause`, `expose` and `perf.trial`, except
a `play` at the end of the stream; any other command that a feature or your player class adds
asks.

A property change is not asked about: it can point a `filesink` at another file or lower a
bitrate. The [undo](#undo) sets properties back, and takes out the elements it put in. It cannot
undo what another command did, or a file that was already written.

It can change the pipeline's shape while it plays, with the commands of
[Changing the pipeline live](live-changes.md), each of which asks first.

## The `api` tool { #api }

`api` calls the [HTTP API](http.md#rest) of the pipeline it runs in, in the same process, as
a client on this machine would: `GET /api/elements/KEY`, `GET /api/graph`, `GET /api/properties`,
`PATCH /api/elements/KEY`, `POST /api/commands/NAME` and the others of the table above. The
[error bodies](http.md#errors), with their `code` and `hint`, come back to the model, so it can
correct a name that is wrong. A result is cut at 16,000 characters, with a note that says so.

With every request to the model it is given an overview of the pipeline: its state (with "ended" when the stream reached its EOS),
whether `perf` is on, the commands that can run now, and each exposed element with its writable
properties, cut at 6,000 characters. After them it lists the elements that are not exposed, as
`Not exposed (POST /api/commands/expose): a, b`, and its instructions tell it to expose one,
such as the `sink` of an `autovideosink`, before it reads or tunes it. Exposing changes nothing in
the pipeline. It reads `GET /api/graph` for the rest.

## The `logs` tool { #logs }

`logs` reads three kinds of entries, from the moment the server started, in a store of the last
5,000:

- **Python's logging**: the records that reach the root logger, which depends on the levels your
  program sets: `mixtape run -v` for mixtape's own.
- **Bus events**: state changes, the end of the stream, errors and warnings of the pipeline.
- **GStreamer's debug lines**, which it reads from the process's ring buffer logger, the one
  that [`perf`](perf.md) reads its tracers from. The first use installs it, and it echoes the
  lines that are not tracers' to where GStreamer would have written them.

The model can filter by source, by level, by text an entry contains (ignoring case) and by age,
and gets at most 200 entries, the newest, each cut at 500 characters and 16,000 in all.

GStreamer writes debug lines only for the categories whose level allows them, so the tool can
raise the level of a category, written as in `GST_DEBUG` (`queue:5`), for 10 seconds by default
and 60 at most. The level goes back by itself, to what your `GST_DEBUG` set, when the time is up,
and when the server stops. A level up to INFO (4) is free, and one above it costs the pipeline
time, so you are asked first. A pattern that covers `GST_TRACER`, which `perf` reads, is refused.

## Measure a change: `perf.trial` { #perf-trial }

To find out whether a change makes something better, the assistant runs
[`perf.trial`](perf.md#trial): it sets the values, measures before, during and after, puts them
back, and returns what changed and how much the measure moves on its own. It runs without
asking: it puts the values back unless `keep` is true, and a kept trial is recorded for
[undo](#undo). It needs the `perf` feature, as above; without it the command does not exist,
and the overview says so. It cannot run at the end of the stream ("the stream ended: play it
again first").

Stop, on the page, cancels a trial that is running, and the trial puts the values back.

## Undo { #undo }

Every change the assistant makes, a property it sets or an element it puts in, is recorded in
the player's [history](live-changes.md#history) with the origin `assistant`: with its path, the
value before and the value after for a property, or the element for a change of the pipeline. A
trial that keeps its values (`keep`) is recorded too, one change for each property it set. Undo
reverts the changes of the assistant, the last first, and removes them from the history: the
values come back and the elements go. The changes you made stay, and you can undo any of them,
the assistant's too, with `undo`, one change at a time. A change that cannot be undone is reported with
its `error`, stays in the history, and the rest are undone still. When you have changed the
same element since, Undo keeps the assistant's change and reports it as kept.

The history serves the whole server: a change made in one chat is undone from another.

## On the page { #the-page }

The chat has the conversation, the calls the assistant makes with their results, a card to
approve or deny each call that asks, a Stop button that ends the turn, and Undo. A turn ends
after 30 requests to the model or 60 calls of tools. Each chat has its own history, and closing
the page ends a running turn.

A new chat shows three questions to start from, such as "Why is a queue filling up?":

![The control page with the assistant panel open and empty: a line that says to ask about the running pipeline, three suggested questions, and the box to type in](images/assistant.png)

After a question, the turn is on the page. Here the question was "The ticks are too loud, turn
them down a bit", and a scripted model stood in for a real one: the header names it,
`function:scripted`, and its token counts are not a real model's. In the panel, each call is a
line with its result behind it (`GET /api/properties`, `PATCH /api/properties` with
`gain: 0.4`), the answer follows, and the blue banner counts the changes, with *Undo all*. In the page, *Undo set gain* in the graph's header names the change,
and the `gain` slider has moved to 0.4:

![The control page of the Studio with the assistant panel open after a question: the user's message, two calls, GET /api/properties and PATCH /api/properties gain: 0.4, the answer, the banner "1 property change by the assistant" with an Undo all button, and on the page the graph's header with "Undo set gain" and the gain slider at 0.4](images/assistant-answer.png)

The page and the server talk over a WebSocket, `/api/assistant/chat`, and the page reads the
model and the number of changes from `/api/assistant`, which answers 200 with `{"model": null,
"changes": 0}` when the server has no assistant. Both belong to the page: their messages
may change in any release, and a program of yours should use the [HTTP API](http.md) instead.

## Where it listens { #loopback }

The chat spends your API key and can change the pipeline, and the server has no
authentication. The assistant is therefore served on a loopback address only, and
`mixtape run` refuses to start it otherwise, with exit status 2. Without `--http`:

```console
$ mixtape run --assistant test "videotestsrc ! fakesink"; echo "exit status $?"
error: --assistant needs --http: 'mixtape run --help' shows the usage
exit status 2
```

On an address that is not loopback, such as the `0.0.0.0` that [`--http`](cli.md#the-http-option)
accepts for other uses, and with `--allow-host`, whose names let other machines through a proxy:

```console
$ mixtape run --http 0.0.0.0:8047 --assistant test "videotestsrc ! fakesink"; echo "exit status $?"
$ mixtape run --http 8047 --allow-host box.example --assistant test "videotestsrc ! fakesink"; echo "exit status $?"
error: --assistant needs --http on a loopback address, not 0.0.0.0: the assistant listens on this machine only, as --http PORT does (127.0.0.1); from another one, open an SSH tunnel: ssh -L PORT:127.0.0.1:PORT host
exit status 2
error: --assistant cannot be used with --allow-host: the assistant listens on this machine only, as --http PORT does (127.0.0.1); from another one, open an SSH tunnel: ssh -L PORT:127.0.0.1:PORT host
exit status 2
```

To reach the page from another machine, forward the port with SSH, and open
`http://127.0.0.1:PORT` on the machine you are at. The `Host` check of the
[Security](http.md#security) section applies to the chat's WebSocket as it does to the API.

In code, `create_app` and `serve` raise `ValueError` for an `assistant` on any other address.
With `--json`, `mixtape run` reports these refusals with the codes `assistant_not_loopback` and
`assistant_model`: see the [error codes](cli.md#error-codes).

## Models and keys { #models }

`--assistant NAME` takes one of these:

| `NAME` | The model |
|---|---|
| `anthropic` | mixtape's default for Anthropic: `anthropic:claude-sonnet-5-5` |
| `openai` | mixtape's default for OpenAI: `openai:gpt-6.2-sol` |
| `auto` | the default of [the provider of the key](#auto) |
| `PROVIDER:MODEL` | any name that pydanticAI knows, such as `anthropic:claude-sonnet-5-5` |
| `test` | pydanticAI's own test model, [as above](#start): no key, no network |

For a provider other than Anthropic and OpenAI, install pydanticAI's extra for it, such as
`pydantic-ai-slim[google]`, and see the
[provider list](https://pydantic.dev/docs/ai/models/overview/) for the names and the variables.
A name that does not exist, and a key that is not in the environment, stop `mixtape run` before
it plays, with exit status 2 and pydanticAI's own words (`assistant_model` with `--json`):

```console
$ mixtape run --http 8047 --assistant nope:x "videotestsrc ! fakesink"; echo "exit status $?"
$ env -u MIXTAPE_ASSISTANT_KEY -u ANTHROPIC_API_KEY -u OPENAI_API_KEY mixtape run --http 8047 --assistant openai "videotestsrc ! fakesink"; echo "exit status $?"
error: --assistant nope:x: Unknown model: nope:x
exit status 2
error: --assistant openai: Set the `OPENAI_API_KEY` environment variable or pass it via `OpenAIProvider(api_key=...)` to use the OpenAI provider. To try Pydantic AI without an API key, use the built-in test model: `Agent('test')`. See https://pydantic.dev/docs/ai/guides/testing/
exit status 2
```

### The key { #key }

The key is `MIXTAPE_ASSISTANT_KEY`, the key of any provider, or else the variable that the
provider's own tools read: `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`. When both are set,
`MIXTAPE_ASSISTANT_KEY` wins. The same name works for every provider, so a script or a service
file does not change with the model. In the first run, `auto` takes Anthropic, the provider of
`MIXTAPE_ASSISTANT_KEY`, not OpenAI, whose variable is set too; the second has a key of
OpenAI's (the keys here are made up: nothing is sent until you chat):

```console
$ OPENAI_API_KEY=sk-proj-another-key MIXTAPE_ASSISTANT_KEY=sk-ant-api03-not-a-real-key mixtape run --http 8047 --assistant auto --timeout 2 "videotestsrc is-live=true ! fakesink"; echo "exit status $?"
$ MIXTAPE_ASSISTANT_KEY=sk-proj-not-a-real-key mixtape run --http 8047 --assistant openai --timeout 2 "videotestsrc is-live=true ! fakesink"; echo "exit status $?"
Serving on http://127.0.0.1:8047
Assistant: anthropic:claude-sonnet-5-5
Timeout: stopping (EOS)…
exit status 124
Serving on http://127.0.0.1:8047
Assistant: openai:gpt-6.2-sol
Timeout: stopping (EOS)…
exit status 124
```

The key is read from the environment only: there is no option for it, which would put it in
your shell's history, and no file. It goes to the provider's client and nowhere else: not to the
logs, to `/api/assistant` or to the `--json` line that [announces the URL](cli.md#http-ready).

mixtape tells whose key it is from its prefix, so a key that does not go with the model is
refused before anything is sent:

| Prefix | Key of |
|---|---|
| `sk-ant-api` | Anthropic |
| `sk-proj-`, `sk-svcacct-`, or `sk-` with `T3BlbkFJ` in it (an older key) | OpenAI |
| `sk-ant-admin`, `sk-admin-` | an admin key of Anthropic or OpenAI: refused, as it cannot call models |

A key with any other prefix goes as it is to the provider that `NAME` names. With a model
of the form `gateway/PROVIDER:MODEL`, it goes to the Pydantic AI Gateway, and a key that is
recognised as Anthropic's or OpenAI's is refused there. The `test` model ignores the key. A
refusal is exit status 2 with the code `assistant_key`, and the advice at the end of the line is
the `hint` of the `--json` error:

```console
$ MIXTAPE_ASSISTANT_KEY=sk-ant-api03-not-a-real-key mixtape run --http 8047 --assistant openai "videotestsrc ! fakesink"; echo "exit status $?"
$ MIXTAPE_ASSISTANT_KEY=sk-ant-admin01-not-a-real-key mixtape run --http 8047 --assistant anthropic "videotestsrc ! fakesink"; echo "exit status $?"
error: --assistant openai: MIXTAPE_ASSISTANT_KEY is an Anthropic key, not one for openai: use --assistant anthropic or auto, or set a key for openai
exit status 2
error: --assistant anthropic: MIXTAPE_ASSISTANT_KEY is an admin key, which cannot call models: set an API key of the provider's console instead
exit status 2
```

### `auto`: the provider of the key { #auto }

`--assistant auto` takes the provider from `MIXTAPE_ASSISTANT_KEY`'s prefix. Without that
variable, it takes the one provider whose own variable is set, and the default model of it:

```console
$ MIXTAPE_ASSISTANT_KEY=sk-ant-api03-not-a-real-key mixtape run --http 8047 --assistant auto --timeout 2 "videotestsrc is-live=true ! fakesink"; echo "exit status $?"
Serving on http://127.0.0.1:8047
Assistant: anthropic:claude-sonnet-5-5
Timeout: stopping (EOS)…
exit status 124
```

When it cannot tell, it stops with exit status 2 and the code `assistant_key`, and says what to
do. Here there is no key; then both providers' variables are set; then the key has a prefix that
names no provider:

```console
$ env -u MIXTAPE_ASSISTANT_KEY -u ANTHROPIC_API_KEY -u OPENAI_API_KEY mixtape run --http 8047 --assistant auto "videotestsrc ! fakesink"; echo "exit status $?"
$ env -u MIXTAPE_ASSISTANT_KEY ANTHROPIC_API_KEY=sk-ant-api03-not-a-real-key OPENAI_API_KEY=sk-proj-not-a-real-key mixtape run --http 8047 --assistant auto "videotestsrc ! fakesink"; echo "exit status $?"
$ MIXTAPE_ASSISTANT_KEY=not-a-real-key mixtape run --http 8047 --assistant auto "videotestsrc ! fakesink"; echo "exit status $?"
error: --assistant auto: no API key: set MIXTAPE_ASSISTANT_KEY, or ANTHROPIC_API_KEY or OPENAI_API_KEY
exit status 2
error: --assistant auto: ANTHROPIC_API_KEY and OPENAI_API_KEY are both set: name the provider, --assistant anthropic or --assistant openai
exit status 2
error: --assistant auto: the provider of MIXTAPE_ASSISTANT_KEY cannot be told from its prefix: name it, as in --assistant PROVIDER:MODEL
exit status 2
```

### A model that its provider retired { #deprecated }

When pydanticAI marks a model as deprecated by its provider, `mixtape run` warns at the start,
with the retirement date and the replacement that the provider's notice names, and starts
anyway: a model past its retirement date fails at the first chat, unless its provider answers
with another model. With `--json`, the warning has the code `model_deprecated`. This model was
retired in 2025:

```console
$ MIXTAPE_ASSISTANT_KEY=sk-ant-api03-not-a-real-key mixtape run --http 8047 --assistant anthropic:claude-3-5-sonnet-20240620 --timeout 2 "videotestsrc is-live=true ! fakesink"; echo "exit status $?"
warning: anthropic:claude-3-5-sonnet-20240620 is deprecated by its provider, which retired it on 2025-10-28: it recommends --assistant anthropic:claude-sonnet-5-5
Serving on http://127.0.0.1:8047
Assistant: anthropic:claude-3-5-sonnet-20240620
Timeout: stopping (EOS)…
exit status 124
```


### How the default models are kept current { #defaults }

A provider retires its models, with notice: Anthropic gives at least 60 days
([model deprecations](https://platform.claude.com/docs/en/about-claude/model-deprecations)), and
OpenAI at least six months for a generally available model
([deprecations](https://developers.openai.com/api/docs/deprecations)). mixtape's default for a
provider is the model of its everyday tier, `DEFAULT_MODELS` in `mixtape.interfaces.assistant`.
A change of a default changes what the assistant costs and answers, so it has a line in the
[Changelog](changelog.md). The tests fail once pydanticAI marks a default deprecated, and a
workflow runs them every week with the newest pydanticAI, which knows of a deprecation before
the locked version does: the default changes during the notice period. A `PROVIDER:MODEL` that
you name yourself never changes under you.

## What the provider gets { #provider }

Everything the model reads goes to its provider: the overview of the pipeline in each turn, the
results of the tools, which include property values, element names, caps and log lines, and what
you type. Do not use a provider that you would not send those to. The tools' results are
data to the model, and its instructions say to ignore any instruction in them, but a model can
be fooled by a log line: what limits a call that it should not make is the
[approval](#permissions), not that instruction.

## In code { #in-code }

`mixtape run --assistant` builds an `Assistant(player, model, api_key=...)`, from
`mixtape.interfaces.assistant`, with the value of `MIXTAPE_ASSISTANT_KEY` as the `api_key`, and
gives it to [`serve()`](http.md#in-code) as `assistant=`, which starts it with the server. The
`model` is any of the [names above](#models), such as `"anthropic"`, and `api_key` is optional:
without it, the provider reads its own variable. `Assistant` raises `AssistantKeyError`, a
`ValueError`, for the refusals of [the key](#key) and of [`auto`](#auto); `DEFAULT_MODELS`, the
dict of the default models, is exported from the same module.
`create_app()` takes the same argument, but does not start it: start it yourself with
`async with assistant:`, or it keeps no logs or bus events. The `model` can also be a
pydanticAI model you made yourself, which is how the tests of mixtape run it with a scripted
model and no network.
