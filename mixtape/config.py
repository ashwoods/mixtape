"""The config files of the command line: `mixtape.toml`, or `[tool.mixtape]` in a
`pyproject.toml`, found by walking up from the current folder, and the user's
`$XDG_CONFIG_HOME/mixtape/mixtape.toml` (`~/.config/mixtape/mixtape.toml`).

This reads the files and checks their shape and the TOML type of each value; the command line
checks the values with its own parsers, as it does those of its options. It imports neither
GStreamer nor Typer.
"""

from __future__ import annotations

import difflib
import os
import re
import tomllib
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn

FILE_NAME = "mixtape.toml"

COMMANDS: dict[str, tuple[str, ...]] = {
    "run": (
        "target",
        "set",
        "http",
        "allow-host",
        "assistant",
        "edits",
        "timeout",
        "expose-all",
        "expose",
        "feature",
    ),
    "inspect": ("target", "expose-all", "expose", "feature"),
    "perf compare": ("threshold",),
}
"""The keys a file may set for each command that reads them: its long option names, and
`target`. Never `--json` or `--events`: a file must not change what a script reads."""

TABLES: dict[str, tuple[str, ...]] = {
    "run": ("run",),
    "inspect": ("inspect",),
    "perf compare": ("perf", "compare"),
}
"""The table of each command, whose keys win over the top-level ones"""

KEYS = frozenset(key for keys in COMMANDS.values() for key in keys)
PIPELINE_KEYS = frozenset(COMMANDS["run"] + COMMANDS["inspect"])
LISTS = frozenset({"set", "allow-host", "expose", "feature"})
STRINGS = frozenset({"target", "assistant", "edits"})
TOP_TABLES = ("run", "inspect", "perf", "pipelines")
NUMBERS = frozenset({"timeout", "threshold"})
OWN = ("set", "edits", "expose")
"""The keys that name the elements of a pipeline, or keep its changes: a `[pipelines.NAME]`
takes them from its own table only, not from the top level or `[run]`."""

REFUSED = {
    "json": "a file must not change what a script reads: pass --json",
    "events": "a file must not change what a script reads: pass --events",
    "verbose": "pass -v",
    "config": "pass --config FILE, or set MIXTAPE_CONFIG_FILE",
    "no-config": "pass --no-config, or set MIXTAPE_NO_CONFIG",
}
"""Options that a file cannot set, with what to do instead"""

SECRET = re.compile(r"key|token|secret|password", re.IGNORECASE)
SECRET_HINT = (
    "an API key goes in MIXTAPE_ASSISTANT_KEY or the provider's own variable, never in a file"
)
PIPELINE_NAME = re.compile(r"[A-Za-z0-9_][\w-]*")
PLAYER_FILE = re.compile(r"(?P<path>.+\.py):(?P<attribute>[A-Za-z_][\w.]*)")
CONFIG_HINT = "mixtape config lists the files and the keys of each command"


class ConfigError(Exception):
    """A config file that cannot be read or has a key or a value it cannot have, or a `@NAME`
    target that no file has; `code` is the error code of `--json`, and `hint` says what to do."""

    def __init__(self, message: str, hint: str | None = None, code: str = "config_error"):
        super().__init__(message)
        self.hint = hint
        self.code = code


@dataclass(frozen=True)
class Setting:
    """A value of a file, as the command line takes it: a string, a list of strings (the words
    of `target`, or a repeatable option), a bool or a number given as a string."""

    value: Any
    file: Path
    key: str  # where in the file, dotted: `run.http`, `pipelines.demo.set`

    @property
    def arg(self) -> Any:
        """The value as the option's parser takes it: a number as a string."""
        if isinstance(self.value, int | float) and not isinstance(self.value, bool):
            return str(self.value)
        return self.value


@dataclass(frozen=True)
class File:
    path: Path
    scope: str  # project, user, or explicit (--config FILE, MIXTAPE_CONFIG_FILE)


@dataclass
class Config:
    """The settings of the files that were read, the user's then the project's: each file gives
    a command its settings, the project's winning key by key, and a `[pipelines.NAME]` of the
    project's replaces the user's of that name whole."""

    files: list[File] = field(default_factory=list)
    chosen_by: str = "discovery"  # or --config, MIXTAPE_CONFIG_FILE, --no-config, MIXTAPE_NO_CONFIG
    values: list[dict[tuple[str, ...], Setting]] = field(default_factory=list)  # of each file
    warnings: list[tuple[str, str]] = field(default_factory=list)  # (code, message)

    def pipelines(self) -> dict[str, dict[str, Setting]]:
        """The settings of each `[pipelines.NAME]`, by name."""
        found: dict[str, dict[str, Setting]] = {}
        for values in self.values:
            tables: dict[str, dict[str, Setting]] = {}
            for path, setting in values.items():
                if path[0] == "pipelines":
                    tables.setdefault(path[1], {})[path[2]] = setting
            found.update(tables)
        return found

    def pipeline(self, name: str) -> dict[str, Setting]:
        """The settings of `[pipelines.NAME]`. Raises ConfigError, code `bad_target`, when no
        file has it."""
        pipelines = self.pipelines()
        if name in pipelines:
            return pipelines[name]
        if not self.files:
            reason = "no config file was found" if self.chosen_by == "discovery" else None
            raise ConfigError(
                f"no pipeline @{name}: {reason or f'no config file is read ({self.chosen_by})'}",
                "mixtape config shows where it looks",
                "bad_target",
            )
        close = difflib.get_close_matches(name, pipelines, n=1)
        if close:
            hint = f"did you mean @{close[0]}?"
        elif pipelines:
            hint = "the pipelines are " + ", ".join(f"@{n}" for n in sorted(pipelines))
        else:
            hint = "a file names one in a [pipelines.NAME] table"
        files = " or ".join(shown(file.path) for file in self.files)
        raise ConfigError(f"no pipeline @{name} in {files}", hint, "bad_target")

    def settings(self, command: str, target: Sequence[str] | None = None) -> dict[str, Setting]:
        """The settings of `command`, by key, each layer over the one before: the top-level keys,
        the command's table, and `[pipelines.NAME]` when the target is `@NAME`, either `target`
        (the words given) or else the `target` of the files."""
        keys = COMMANDS[command]
        found: dict[str, Setting] = {}
        for values in self.values:
            for prefix in ((), TABLES[command]):
                for key in keys:
                    if (setting := values.get((*prefix, key))) is not None:
                        found[key] = setting
        name = None
        if target:
            if target[0].startswith("@"):
                name = target[0][1:]
                if len(target) > 1:
                    raise ConfigError(
                        f"{target[0]} is a pipeline of the config file and takes no further words",
                        "quote a pipeline description that starts with @",
                        "bad_target",
                    )
        elif "target" in found and found["target"].value[0].startswith("@"):
            name = found["target"].value[0][1:]
        if name is not None:
            pipeline = self.pipeline(name)
            for key in OWN:
                found.pop(key, None)
            found.update((key, pipeline[key]) for key in keys if key in pipeline)
        return found


def shown(path: Path) -> str:
    """A path as a person reads it: `./mixtape.toml` in the current folder, `../mixtape.toml` in
    one above, `~/…` in the home folder."""
    cwd = Path.cwd()
    if path.is_relative_to(cwd):
        return f"./{path.relative_to(cwd)}"
    if path.parent in cwd.parents:
        return os.path.relpath(path, cwd)
    home = Path.home()
    if path.is_relative_to(home):
        return f"~/{path.relative_to(home)}"
    return str(path)


def user_file() -> Path:
    """`$XDG_CONFIG_HOME/mixtape/mixtape.toml`, by default under `~/.config`, on macOS too. A
    relative XDG_CONFIG_HOME is ignored, as the XDG specification says."""
    base = os.environ.get("XDG_CONFIG_HOME", "")
    folder = Path(base) if os.path.isabs(base) else Path.home() / ".config"
    return folder / "mixtape" / FILE_NAME


def project_file(start: Path) -> tuple[File | None, list[tuple[str, str]]]:
    """The first `mixtape.toml`, or `pyproject.toml` with a `[tool.mixtape]` table, from
    `start` up to the folder that has `.git`, and a warning when a folder has both. A file of
    another user is passed over with a warning, as in a shared /tmp."""
    warnings: list[tuple[str, str]] = []
    for folder in (start, *start.parents):
        own, pyproject = folder / FILE_NAME, folder / "pyproject.toml"
        has_table = _has_tool_table(pyproject)
        if own.is_file() and _owned(own, warnings):
            if has_table:
                message = (
                    f"{shown(pyproject)} has a [tool.mixtape] table too: it is ignored, as "
                    f"{shown(own)} wins"
                )
                warnings.append(("config_ignored", message))
            return File(own, "project"), warnings
        if has_table and _owned(pyproject, warnings):
            return File(pyproject, "project"), warnings
        if (folder / ".git").exists():  # a folder, or a file in a worktree
            break
    return None, warnings


def _owned(path: Path, warnings: list[tuple[str, str]]) -> bool:
    """Whether the current user owns `path`; if not, a warning says it is ignored."""
    if path.stat().st_uid == os.getuid():
        return True
    warnings.append(("config_ignored", f"{shown(path)} is ignored: another user owns it"))
    return False


def _has_tool_table(pyproject: Path) -> bool:
    """Whether `pyproject` has a `[tool.mixtape]` table. One that does not name mixtape is not
    parsed, and one that cannot be read or is not TOML has none: it is not mixtape's file."""
    try:
        data = pyproject.read_bytes()
    except OSError:
        return False
    try:
        text = data.decode()
    except UnicodeDecodeError:
        if b"tool.mixtape" in data:  # it is meant to be mixtape's: say what is wrong
            _parse(pyproject)
        return False
    if "mixtape" not in text:
        return False
    try:
        tool = tomllib.loads(text).get("tool", {})
    except tomllib.TOMLDecodeError:
        if "tool.mixtape" in text:  # it is meant to be mixtape's: say what is wrong
            _parse(pyproject)
        return False
    return isinstance(tool, dict) and "mixtape" in tool


def load(
    explicit: Path | None = None, *, disabled: bool = False, chosen_by: str = "discovery"
) -> Config:
    """Read the files: `explicit` alone when it is given, none when `disabled`, else the user's
    file and the project's, the project's winning key by key. Raises ConfigError."""
    config = Config(chosen_by=chosen_by)
    if disabled:
        return config
    if explicit is not None:
        path = explicit.resolve()
        if not path.is_file():
            raise ConfigError(
                f"the config file {explicit} does not exist", f"check the path of {chosen_by}"
            )
        config.files.append(File(path, "explicit"))
    else:
        user = user_file()
        if user.is_file():
            config.files.append(File(user, "user"))
        project, config.warnings = project_file(Path.cwd())
        if project is not None and not (user.is_file() and user.samefile(project.path)):
            config.files.append(project)
    config.values = [_read(file.path) for file in config.files]
    return config


def _parse(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"{shown(path)} cannot be read: {exc.strerror}") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{shown(path)} is not valid TOML: {exc}") from None


def _read(path: Path) -> dict[tuple[str, ...], Setting]:
    """The settings of one file, by key path, checked."""
    data = _parse(path)
    if path.name == "pyproject.toml":
        tool = data.get("tool")
        table = tool.get("mixtape") if isinstance(tool, dict) else None
        if not isinstance(table, dict):
            raise ConfigError(f"{shown(path)} has no [tool.mixtape] table")
        data = table
    reader = _Reader(path)
    for key, value in data.items():
        if key in ("run", "inspect"):
            reader.table((key,), value, COMMANDS[key], f"mixtape {key}")
        elif key == "perf":
            for sub, table in reader.tables((key,), value).items():
                if sub != "compare":
                    reader.unknown(f"perf.{sub}", ["perf.compare"], "the table of perf is compare")
                reader.table(
                    ("perf", "compare"), table, COMMANDS["perf compare"], "mixtape perf compare"
                )
        elif key == "pipelines":
            for name, table in reader.tables((key,), value).items():
                reader.pipeline(name, table)
        else:
            reader.value((), key, value, KEYS, "")
    return reader.found


class _Reader:
    def __init__(self, path: Path):
        self.path = path
        self.found: dict[tuple[str, ...], Setting] = {}

    def tables(self, prefix: tuple[str, ...], value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            self.invalid(".".join(prefix), "a table", value)
        return value

    def table(
        self, prefix: tuple[str, ...], value: Any, keys: Collection[str], command: str
    ) -> None:
        for key, item in self.tables(prefix, value).items():
            self.value(prefix, key, item, keys, command)

    def pipeline(self, name: str, value: Any) -> None:
        prefix = ("pipelines", name)
        if not PIPELINE_NAME.fullmatch(name):
            raise ConfigError(
                f"{name!r} in {shown(self.path)} is not a pipeline name",
                "use letters, digits, _ and -, as in [pipelines.my-demo]",
            )
        table = self.tables(prefix, value)
        if "target" not in table:
            raise ConfigError(
                f"[pipelines.{name}] in {shown(self.path)} has no target",
                'add one, as in target = "videotestsrc ! autovideosink"',
            )
        for key, item in table.items():
            self.value(prefix, key, item, PIPELINE_KEYS, "a pipeline")
        if self.found[(*prefix, "target")].value[0].startswith("@"):
            raise ConfigError(
                f"the target of [pipelines.{name}] in {shown(self.path)} is another pipeline",
                "give it a pipeline description or a player class",
            )

    def value(
        self, prefix: tuple[str, ...], key: str, value: Any, keys: Collection[str], command: str
    ) -> None:
        dotted = ".".join((*prefix, key))
        if key not in keys:
            if key in REFUSED or SECRET.search(key):
                raise ConfigError(
                    f"{dotted!r} cannot be set in {shown(self.path)}",
                    REFUSED.get(key, SECRET_HINT),
                )
            hint = f"{command} has no --{key}" if key in KEYS and command else None
            known = [".".join((*prefix, k)) for k in keys] + list(TOP_TABLES if not prefix else ())
            self.unknown(dotted, known, hint)
        self.found[(*prefix, key)] = Setting(self.converted(dotted, key, value), self.path, dotted)

    def converted(self, dotted: str, key: str, value: Any) -> Any:
        """The value as the option takes it on the command line; a path relative to the file."""
        if key in LISTS:
            items = [value] if isinstance(value, str) else value
            if not (isinstance(items, list) and all(isinstance(i, str) for i in items)):
                self.invalid(dotted, "a string or a list of strings", value)
            return items
        if key == "expose-all":
            if not isinstance(value, bool):
                self.invalid(dotted, "true or false", value)
            return value
        if key in NUMBERS or key == "http":
            if isinstance(value, bool) or not isinstance(value, int | float | str):
                kind = "a number" if key in NUMBERS else "a string or a number"
                self.invalid(dotted, kind, value)
            if key in NUMBERS and isinstance(value, str):
                self.invalid(dotted, "a number", value)
            return value
        assert key in STRINGS, key
        if not isinstance(value, str) or not value.strip():
            self.invalid(dotted, "a string that is not empty", value)
        if key == "edits":
            return self.relative(value)
        if key == "target":
            if (named := PLAYER_FILE.fullmatch(value)) is not None:
                value = f"{self.relative(named['path'])}:{named['attribute']}"
            return [value]
        return value

    def relative(self, path: str) -> str:
        """A path of the file, relative to its folder, as one relative to the current folder
        when the file is in it or above it, else as an absolute one."""
        expanded = os.path.expanduser(path)
        found = self.path.parent / expanded
        cwd = Path.cwd()
        if os.path.isabs(expanded) or not (
            cwd == self.path.parent or self.path.parent in cwd.parents
        ):
            return os.path.normpath(found)
        return os.path.relpath(found)

    def invalid(self, dotted: str, kind: str, value: Any) -> NoReturn:
        got = {bool: "a boolean", int: "a number", float: "a number", str: "a string"}.get(
            type(value), "a table" if isinstance(value, dict) else "a list"
        )
        raise ConfigError(
            f"invalid value for {dotted!r} in {shown(self.path)}: it is {got}, not {kind}"
        )

    def unknown(self, dotted: str, known: Sequence[str], hint: str | None) -> NoReturn:
        if hint is None:
            close = difflib.get_close_matches(dotted, known, n=1)
            hint = f"did you mean {close[0]!r}?" if close else CONFIG_HINT
        raise ConfigError(f"unknown key {dotted!r} in {shown(self.path)}", hint)
