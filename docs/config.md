# Config files

A config file holds the options that you would otherwise type on every `mixtape run`: the target,
`--set`, `--http`, `--timeout`, `--feature`. It also gives a pipeline a name, so that
`mixtape run @tone` replaces a long description. This page is for people who run `mixtape` often.
The [command line](cli.md) page has the options themselves, and every one of them still works as
a flag, which wins over the file.

## A first file { #first-file }

This is `examples/config/mixtape.toml`, the file that the commands on this page read. They run
from a checkout, in the folder `examples/config`:

```toml
--8<-- "examples/config/mixtape.toml"
```

`mixtape run` with no `TARGET` plays the file's `target`, with its `set` and its `timeout`.
`mixtape run @tone` plays the pipeline that the file names `tone`. Its source is live, so the
file's `timeout` of 1 second stops it, and `mixtape run` exits 124, as [`--timeout`](cli.md#timeout)
does:

```console
$ cd examples/config
$ mixtape run; echo "exit status $?"
$ mixtape run @tone; echo "exit status $?"
Settings from ./mixtape.toml: target, set, timeout
exit status 0
Settings from ./mixtape.toml: target, set, timeout
Timeout: stopping (EOS)…
exit status 124
```

The `Settings from` line is on stderr. It names the keys that the command took from a file, so
that nothing a file sets is a surprise. A command that took
nothing from a file does not print it. With `--json` it is a warning of one line, as the other
warnings are, with the code `config_settings`, so that a script can tell that a file changed
the command:

```console
$ cd examples/config
$ mixtape run --json
{"warning": {"code": "config_settings", "message": "Settings from ./mixtape.toml: target, set, timeout"}}
```

A file is TOML, with the keys and tables that the next sections list. A key that mixtape does
not know is an error, not a setting that is quietly ignored.

## See what mixtape reads: `mixtape config` { #mixtape-config }

`mixtape config` prints the files that the commands read, then each setting of `run`, `inspect`
and `perf compare` with where it comes from: a file and the key in it, or `default`. A `-` is a
setting that nothing gives. Run it first when a command does something you did not type:

```console
$ cd examples/config && mixtape config
Files (found from the current folder, and the user's):
  ./mixtape.toml  (project)

mixtape run:
  target      ../demo.py:Demo  ./mixtape.toml target
  set         gain=0.5         ./mixtape.toml run.set
  http        -                default
  allow-host  -                default
  assistant   -                default
  edits       -                default
  timeout     5                ./mixtape.toml timeout
  expose-all  false            default
  expose      -                default
  feature     -                default

mixtape inspect:
  target      ../demo.py:Demo  ./mixtape.toml target
  expose-all  true             ./mixtape.toml inspect.expose-all
  expose      -                default
  feature     -                default

mixtape perf compare:
  threshold  25  ./mixtape.toml perf.compare.threshold

Pipelines:
  @tone  target   audiotestsrc is-live=true name=src ! fakesink  ./mixtape.toml pipelines.tone.target
         set      src.freq=880                                   ./mixtape.toml pipelines.tone.set
         timeout  1                                              ./mixtape.toml pipelines.tone.timeout

MIXTAPE_ASSISTANT_KEY: not set
```

It also checks every value with the option's own parser, so a bad `http` is an error here, before
any command meets it. On the last line, `MIXTAPE_ASSISTANT_KEY` is masked to the start and the end
of the key, which is enough to tell which one it is:

```console
$ MIXTAPE_ASSISTANT_KEY=sk-ant-api03-not-a-real-key-0000 mixtape config | tail -1
MIXTAPE_ASSISTANT_KEY: sk-ant-…0000
```

`--json` prints the same as one object, for a script: `files` (each with its `path` and `scope`),
`chosen_by`, `commands` (each setting with its `value`, its `source`, and its `file` and `key`
when a file gave it), `pipelines` and `assistant_key`.

## The keys { #keys }

The keys are the long names of the options, and `target`. A value is the TOML type that its
option takes:

| Key | Option | Value | Read by |
|-----|--------|-------|---------|
| `target` | `TARGET` | a string: a pipeline description, `path/to/file.py:Class`, `module:Class`, or `@NAME` | `run`, `inspect` |
| `set` | `--set` | a list of `"PATH=VALUE"` | `run` |
| `http` | `--http` | `8047`, or a string `"[HOST:]PORT"` | `run` |
| `allow-host` | `--allow-host` | a list of names | `run` |
| `assistant` | `--assistant` | a string, the model | `run` |
| `edits` | `--edits` | a string, a path | `run` |
| `timeout` | `--timeout` | a number of seconds | `run` |
| `expose-all` | `--expose-all` | `true` or `false` | `run`, `inspect` |
| `expose` | `--expose` | a list of names | `run`, `inspect` |
| `feature` | `--feature` | a list of `"NAME[,KEY=VALUE…]"` | `run`, `inspect` |
| `threshold` | `--threshold` | a number of percent | `perf compare` |

A repeatable option, the ones that take a list, also takes one string, as a list of one. The
value goes through the same parser as the flag's, so a bad one is refused with the flag's own
words.

A file cannot set `json` or `events`, which change what a script reads, nor `verbose`, `config`
or `no-config`, nor any key whose name has `key`, `token`, `secret` or `password` in it, so that
a secret does not end up in a repository. An API key goes in `MIXTAPE_ASSISTANT_KEY` or the
provider's own variable, as [the assistant page](assistant.md#key) says.

## Tables and precedence { #precedence }

A key can be at the top of the file, where it applies to every command that has that option: a
`timeout` there reaches `run`, and `inspect`, which has no `--timeout`, ignores it. A table
overrides it for one command: `[run]`, `[inspect]` or `[perf.compare]`. A key in a table that the
command does not have is an error: `[inspect]` with `http` says `mixtape inspect has no --http`.
In the file above, `inspect` shows every element with `[inspect] expose-all`, and `run` does not.

For one setting, the first of these that has it wins:

1. a flag on the command line;
2. the table of the named pipeline, when the target is `@NAME`: the project's, or else the
   user's;
3. the table of the command, `[run]`, `[inspect]` or `[perf.compare]`;
4. a key at the top of the file;
5. the user's table of the command, then the top of the user's file, [below](#two-files);
6. the option's default.

A flag **replaces** a list from a file, it does not add to it. The file above has
`set = ["gain=0.5"]`. Run as it is, the player's `gain` is 0.5. With a `--set` of another
property on the command line, the file's `set` is dropped, and `gain` is 1.0 again, as the
`Settings from` line shows (`set` is no longer in it):

```console
$ cd examples/config
$ mixtape run --events jsonl | grep -o -E '"gain": [0-9.]+' | sort -u
$ mixtape run --events jsonl --set vol.mute=true | grep -o -E '"gain": [0-9.]+' | sort -u
Settings from ./mixtape.toml: target, set, timeout
"gain": 0.5
Settings from ./mixtape.toml: target, timeout
"gain": 1.0
```

Variables come into it only to choose the files, [below](#choose), and a flag beats them too.

### Two files { #two-files }

The user's file ([where it is](#where)) is the lowest layer, below the top of the project's
file, except a `[pipelines.NAME]` of the user's, which wins over the project's tables when you
name it. Each file gives a command its settings in the order above, and the project's wins key by
key. So the project's `timeout` at the top of its file beats a `[run] timeout` in the user's.
A `[pipelines.NAME]` of the project's replaces the user's of that name whole, it does not add
to it. `mixtape config` shows which file each setting comes from.

## Named pipelines { #pipelines }

A table `[pipelines.NAME]` names a pipeline. It needs a `target`, and takes any key of `run` and
`inspect`. A name is letters, digits, `_` and `-`. `mixtape run @NAME` and
`mixtape inspect @NAME` use it, and its keys win over the `[run]` or `[inspect]` table and over
the top of the file. A key that the command has no use for, such as `timeout` for `inspect`, is
passed over:

```console
$ cd examples/config
$ mixtape inspect @tone 2>&1 | grep -E '^(Settings|src )'
Settings from ./mixtape.toml: target, expose-all
src (audiotestsrc) — Audio test source
```

A pipeline gets the keys it does not set itself from the table and the top, except `set`,
`expose` and `edits`: those name its elements or keep its changes, so it takes them from its
own table only. `tone` does not take the `gain=0.5` of `[run]`, which it has no property for.

A `@NAME` takes no further words, and the target of a pipeline is a description or a player,
never another pipeline. A file whose top `target` is `"@NAME"` makes that pipeline its default,
so that `mixtape run` and `mixtape inspect` with no target use it:

```console
$ mkdir /tmp/default && cd /tmp/default
$ printf 'target = "@beep"\ntimeout = 1\n\n[pipelines.beep]\ntarget = "audiotestsrc is-live=true ! fakesink"\n' > mixtape.toml
$ mixtape run; echo "exit status $?"
Settings from ./mixtape.toml: target, timeout
Timeout: stopping (EOS)…
exit status 124
```

## Where mixtape looks { #where }

Two files can be read, and a project's wins over the user's:

- **The project's file**, the first of these found from the current folder, looking in each
  folder up to the one that has `.git`, and not above it (outside a repository, up to `/`; a
  file that another user owns is passed over with a warning): a `mixtape.toml`, or a
  `pyproject.toml` with a `[tool.mixtape]` table. A `pyproject.toml` has the same keys under
  `[tool.mixtape]`, and its tables are `[tool.mixtape.run]`, `[tool.mixtape.pipelines.NAME]` and
  so on. A `pyproject.toml` that does not name `tool.mixtape` is passed over, even when it is not
  valid TOML. The nearest file is the only one: a `mixtape.toml` in a subfolder hides the
  project's at its root. A project file that another user owns is ignored, with a
  `config_ignored` warning, as in a shared `/tmp`: a file you do not own is not one you chose.
- **The user's file**, `$XDG_CONFIG_HOME/mixtape/mixtape.toml`, which is
  `~/.config/mixtape/mixtape.toml` when `XDG_CONFIG_HOME` is not set to an absolute path, on macOS
  too. It holds what you want in every project.

When a folder has both a `mixtape.toml` and a `[tool.mixtape]` table, the `mixtape.toml` wins and
a warning, code `config_ignored`, says that the table is ignored:

```console
$ mkdir /tmp/both && cd /tmp/both
$ printf 'timeout = 2\n' > mixtape.toml
$ printf '[tool.mixtape]\ntimeout = 3\n' > pyproject.toml
$ mixtape run "videotestsrc num-buffers=3 ! fakesink"
warning: ./pyproject.toml has a [tool.mixtape] table too: it is ignored, as ./mixtape.toml wins
Settings from ./mixtape.toml: timeout
```

### Paths { #paths }

A path in a file is relative to the file that names it, not to the folder that `mixtape` runs
from: the `edits` file, and the file of a `path/to/file.py:Class` target. `mixtape config` shows
it as a path from the current folder, here from a folder below the file's:

```console
$ mkdir -p /tmp/paths/sub && cd /tmp/paths
$ printf 'target = "app.py:Player"\nedits = "undo.json"\n' > mixtape.toml
$ cd sub && mixtape config | grep -m2 -E '^  (target|edits) '
  target      ../app.py:Player  ../mixtape.toml target
  edits       ../undo.json      ../mixtape.toml edits
```

From a folder that is not the file's or below it, as with `--config` and a file elsewhere, the
path is absolute. A `~` at the start of a path is the home folder.

A `module:Class` target is not a path of the file: it is imported from the current folder, as on
the command line. Write `path/to/file.py:Class` for a player that is relative to the file.

A path inside a pipeline description, such as `filesrc location=clip.mp4`, is not changed: it is
relative to the current folder, as GStreamer reads it.

## Choose the files, or none { #choose }

`--config FILE` reads that file only, not the project's or the user's. `--no-config` reads none,
and a script or an agent that must behave the same on every machine passes it. Both go before
the command or after it, and both are options of `run`, `inspect`, `perf compare` and `config`.
`MIXTAPE_CONFIG_FILE` and `MIXTAPE_NO_CONFIG` do the same from the environment, so that a shell
profile can turn the files off; a flag beats them, and `MIXTAPE_NO_CONFIG` beats
`MIXTAPE_CONFIG_FILE`. The first line of `mixtape config` says which of them is in force:

```console
$ cd examples/config
$ mixtape --no-config config | head -1
$ mixtape config --no-config | head -1
$ MIXTAPE_NO_CONFIG=1 mixtape config | head -1
Files: none (--no-config)
Files: none (--no-config)
Files: none (MIXTAPE_NO_CONFIG is set)
```

`--config` with `--no-config` is a usage error:

```console
$ mixtape run --config examples/config/mixtape.toml --no-config; echo "exit status $?"
error: --config cannot be used with --no-config
Usage: mixtape run [OPTIONS] TARGET...
Try 'mixtape run --help' for help.
exit status 2
```

`mixtape get`, `set`, `call` and `watch` read no file. `--help` works with a file that is
broken, so that you can read it to find out how to fix the file.

## Errors { #errors }

A file that cannot be read, or has a key or a value it cannot have, stops the command with exit
status 2. The message names the file and the key, and the hint says what to do. A key with a
typo gets the close one:

```console
$ mkdir /tmp/typo && cd /tmp/typo
$ printf '[run]\nhtp = 8047\n' > mixtape.toml
$ mixtape run "videotestsrc ! fakesink"; echo "exit status $?"
$ mixtape run --json "videotestsrc ! fakesink"
error: unknown key 'run.htp' in ./mixtape.toml: did you mean 'run.http'?
exit status 2
{"error": {"code": "config_error", "message": "unknown key 'run.htp' in ./mixtape.toml", "hint": "did you mean 'run.http'?"}}
```

With `--json` the error is one line, and its `code`, `config_error`, is the one to match on. The
other [error codes](cli.md#error-codes) are unchanged. A file that cannot be read at all, with no
permission, is `error: ./mixtape.toml cannot be read: Permission denied`, also `config_error`.
A `@NAME` that no file has is `bad_target`, and the hint names the close one:

```console
$ mkdir /tmp/missing && cd /tmp/missing
$ printf '[pipelines.tone]\ntarget = "audiotestsrc is-live=true ! fakesink"\n' > mixtape.toml
$ mixtape run @tne; echo "exit status $?"
$ mixtape run --json @tne
error: no pipeline @tne in ./mixtape.toml: did you mean @tone?
exit status 2
{"error": {"code": "bad_target", "message": "no pipeline @tne in ./mixtape.toml", "hint": "did you mean @tone?"}}
```

A value that its option refuses reads as the option's own error, with the key and the file
instead of the flag. A value of the wrong TOML type says which it is:

```console
$ mkdir /tmp/value && cd /tmp/value
$ printf '[run]\nhttp = "abc"\n' > mixtape.toml
$ mixtape run "videotestsrc ! fakesink"; echo "exit status $?"
$ printf 'timeout = "3"\n' > mixtape.toml
$ mixtape run "videotestsrc ! fakesink"; echo "exit status $?"
error: invalid value for 'run.http' in ./mixtape.toml: 'abc' is not [HOST:]PORT
exit status 2
error: invalid value for 'timeout' in ./mixtape.toml: it is a string, not a number
exit status 2
```

A key that a file cannot set says what to do instead:

```console
$ mkdir /tmp/secret && cd /tmp/secret
$ printf '[run]\nassistant-key = "sk-not-a-real-key"\n' > mixtape.toml
$ mixtape run "videotestsrc ! fakesink"; echo "exit status $?"
error: 'run.assistant-key' cannot be set in ./mixtape.toml: an API key goes in MIXTAPE_ASSISTANT_KEY or the provider's own variable, never in a file
exit status 2
```

[Troubleshooting](troubleshooting.md#config-unknown-key) has these messages by their text.

## Before you run a file you did not write { #risks }

A config file is read without being asked for, so these are what it can do to you:

- **`http` makes `mixtape run` serve until Ctrl-C.** A command that you type with no `--http`
  starts a server when the file has one, and no longer ends at the EOS. The `Settings from` line
  names `http` when that happens, and `--no-config` turns the file off. A file can also set
  `http = "0.0.0.0:8047"` with `allow-host`, which serves on every interface with no
  authentication, as the flags do. Here the `--timeout` is
  the flag's, to end the run; without it, the run serves until Ctrl-C:

    ```console
    $ mkdir /tmp/serve && cd /tmp/serve
    $ printf 'http = 8047\n' > mixtape.toml
    $ mixtape run --timeout 1 "videotestsrc num-buffers=5 ! fakesink"; echo "exit status $?"
    Settings from ./mixtape.toml: http
    Serving on http://127.0.0.1:8047
    End of stream: still serving, Play starts it again
    Timeout: stopping (EOS)…
    exit status 124
    ```

- **A repository that you clone can carry a `mixtape.toml`, or a `[tool.mixtape]` table in its
  `pyproject.toml`.** It can turn on `--http`, or `--assistant`, which sends what the
  pipeline shows to a model's provider with your key (see [what the provider
  gets](assistant.md#provider)). It can also name a `target` that is a player class, whose module
  `mixtape run` imports, and so runs, when you give it no target of your own. Run `mixtape config` in a folder
  you do not know before you run anything else in it, and use `--no-config` when you do not
  want its file.
- **A flag replaces a list**, as [above](#precedence). A `--allow-host` or `--feature` on the
  command line drops the file's, and so does the `--set` that you add to fix one value.
