"""The config files of the command line: `mixtape.toml`, `[tool.mixtape]` and the user's file,
how they are found and merged, `@NAME` pipelines, errors and `mixtape config`."""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from mixtape import cli
from mixtape.cli import main

QUICK = "fakesrc num-buffers=1 ! fakesink name=out"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository with its own folder and a user config folder, as the current folder, with
    the config files on."""
    monkeypatch.delenv("MIXTAPE_NO_CONFIG")
    monkeypatch.delenv("MIXTAPE_ASSISTANT_KEY", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    monkeypatch.chdir(root)
    return root


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def user_file(project: Path) -> Path:
    return project.parent / "xdg" / "mixtape" / "mixtape.toml"


@pytest.fixture
def played(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """What `run` plays with, without playing: the player's description and `_play`'s
    arguments."""
    calls: list[dict[str, Any]] = []
    load = cli._load_player

    def load_player(words: list[str], *args: Any) -> Any:
        calls.append({"target": " ".join(words)})
        return load(words, *args)

    async def play(
        player: Any, verbose: int, assignments: Any = (), http: Any = None, **kw: Any
    ) -> int:
        calls[-1].update({"set": assignments, "http": http, **kw})
        return 0

    monkeypatch.setattr(cli, "_load_player", load_player)
    monkeypatch.setattr(cli, "_play", play)
    return calls


def settings(capsys: pytest.CaptureFixture[str], *args: str) -> dict[str, Any]:
    assert main(["config", "--json", *args]) == 0
    return json.loads(capsys.readouterr().out)


def error(capsys: pytest.CaptureFixture[str], *args: str) -> dict[str, Any]:
    assert main([*args, "--json"]) == 2
    return json.loads(capsys.readouterr().err)["error"]


# -- finding the files -- #


def test_no_files(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    found = settings(capsys)
    assert found["files"] == []
    assert found["commands"]["run"]["http"] == {"value": None, "source": "default"}


def test_found_from_a_subfolder_and_not_above_the_repository(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project.parent / "mixtape.toml", "nonsense = 1")  # above .git: never read
    write(project / "mixtape.toml", "[run]\nhttp = 8047")
    monkeypatch.chdir(write(project / "a" / "b" / "x", "").parent)
    found = settings(capsys)
    assert found["files"] == [{"path": str(project / "mixtape.toml"), "scope": "project"}]
    assert found["commands"]["run"]["http"]["value"] == 8047
    assert found["commands"]["run"]["http"]["key"] == "run.http"


def test_pyproject_table(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(project / "pyproject.toml", "[project]\nname = 'x'\n[tool.mixtape.run]\ntimeout = 3")
    found = settings(capsys)
    assert found["files"] == [{"path": str(project / "pyproject.toml"), "scope": "project"}]
    assert found["commands"]["run"]["timeout"]["value"] == 3


def test_a_pyproject_without_the_table_is_passed_over(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project / "mixtape.toml", "[run]\ntimeout = 3")
    write(project / "sub" / "pyproject.toml", "this is [not toml")  # never parsed
    monkeypatch.chdir(project / "sub")
    assert settings(capsys)["files"][0]["path"] == str(project / "mixtape.toml")


def test_mixtape_toml_wins_over_pyproject(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project / "mixtape.toml", "[run]\ntimeout = 3")
    write(project / "pyproject.toml", "[tool.mixtape.run]\ntimeout = 4")
    assert main(["config", "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["commands"]["run"]["timeout"]["value"] == 3
    warning = json.loads(captured.err)["warning"]
    assert warning == {
        "code": "config_ignored",
        "message": "./pyproject.toml has a [tool.mixtape] table too: it is ignored, as "
        "./mixtape.toml wins",
    }


def test_the_project_file_wins_key_by_key_over_the_users(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(user_file(project), "feature = ['perf']\n[run]\nhttp = 8047\ntimeout = 9")
    write(project / "mixtape.toml", "[run]\nhttp = 8048")
    found = settings(capsys)
    assert [f["scope"] for f in found["files"]] == ["user", "project"]
    run = found["commands"]["run"]
    assert (run["http"]["value"], run["http"]["file"]) == (8048, str(project / "mixtape.toml"))
    assert (run["timeout"]["value"], run["timeout"]["file"]) == (9, str(user_file(project)))
    assert run["feature"]["value"] == ["perf"]


def test_the_projects_top_level_keys_win_over_the_users_tables(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(user_file(project), "[run]\ntimeout = 60\nfeature = ['leaks']")
    write(project / "mixtape.toml", "timeout = 1")
    run = settings(capsys)["commands"]["run"]
    assert (run["timeout"]["value"], run["timeout"]["key"]) == (1, "timeout")
    assert run["feature"]["value"] == ["leaks"]


def test_a_projects_pipeline_replaces_the_users_whole(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(
        user_file(project),
        "[pipelines.cam]\ntarget = 'v4l2src ! autovideosink'\nset = ['src.device=/dev/video2']\n"
        "[pipelines.mine]\ntarget = 'fakesrc ! fakesink'",
    )
    write(project / "mixtape.toml", f"[pipelines.cam]\ntarget = '{QUICK}'")
    pipelines = settings(capsys)["pipelines"]
    assert list(pipelines["cam"]) == ["target"]
    assert pipelines["cam"]["target"]["value"] == [QUICK]
    assert pipelines["mine"]["target"]["file"] == str(user_file(project))


def test_a_pyproject_that_is_not_mixtapes_is_passed_over(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project / "pyproject.toml", "").write_bytes(b"name = '\xff mixtape'")
    assert settings(capsys)["files"] == []
    write(project / "pyproject.toml", "dependencies = ['mixtape'")  # not TOML
    assert settings(capsys)["files"] == []
    write(project / "pyproject.toml", "[tool]\nmixtape.run.timeout = 3")
    assert settings(capsys)["commands"]["run"]["timeout"]["value"] == 3
    write(project / "pyproject.toml", "").write_bytes(b"[tool.mixtape]\nx = '\xff'")
    assert error(capsys, "config")["message"].startswith("./pyproject.toml is not valid TOML")
    write(project / "pyproject.toml", "tool = 1")
    assert error(capsys, "config", "--config", "pyproject.toml")["message"] == (
        "./pyproject.toml has no [tool.mixtape] table"
    )


def test_a_file_that_cannot_be_read(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(project / "mixtape.toml", "").write_bytes(b"timeout = '\xff'")
    assert error(capsys, "run", QUICK)["message"].startswith("./mixtape.toml is not valid TOML")
    (project / "mixtape.toml").unlink()
    (project / "mixtape.toml").mkdir()  # a folder: passed over
    assert settings(capsys)["files"] == []
    assert error(capsys, "config", "--config", ".")["message"].startswith(
        "the config file . does not exist"
    )


def test_a_project_file_of_another_user_is_ignored(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project / "mixtape.toml", "[run]\nhttp = '0.0.0.0:8047'")
    monkeypatch.setattr("os.getuid", lambda: -1)
    assert main(["config", "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["files"] == []
    assert json.loads(captured.err)["warning"] == {
        "code": "config_ignored",
        "message": "./mixtape.toml is ignored: another user owns it",
    }


def test_config_flags_and_variables(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project / "mixtape.toml", "[run]\ntimeout = 3")
    other = write(project / "other.toml", "[run]\ntimeout = 4")
    timeout = lambda *args: settings(capsys, *args)["commands"]["run"]["timeout"]["value"]  # noqa: E731
    assert timeout("--config", str(other)) == 4
    assert timeout("--no-config") is None
    monkeypatch.setenv("MIXTAPE_CONFIG_FILE", str(other))
    assert timeout() == 4
    monkeypatch.setenv("MIXTAPE_NO_CONFIG", "1")
    assert timeout() is None  # it wins over MIXTAPE_CONFIG_FILE
    assert timeout("--config", "mixtape.toml") == 3  # a flag wins over the variables
    assert main(["--config", "other.toml", "config", "--no-config"]) == 2
    assert "--config cannot be used with --no-config" in capsys.readouterr().err


# -- what a command takes -- #


def test_layers_and_flags(
    project: Path, played: list[dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    write(
        project / "mixtape.toml",
        f"""
        target = "{QUICK}"
        timeout = 1
        set = ["out.sync=true"]
        [run]
        timeout = 2
        http = 8047
        [pipelines.mine]
        target = "videotestsrc num-buffers=1 ! fakesink name=out"
        timeout = 3
        """.replace("        ", ""),
    )
    assert main(["run"]) == 0
    assert played[-1]["target"] == QUICK
    assert (played[-1]["timeout"], played[-1]["http"]) == (2, ("127.0.0.1", 8047))
    assert capsys.readouterr().err == "Settings from ./mixtape.toml: target, set, http, timeout\n"
    assert main(["run", "@mine", "--set", "out.async=false", "--http", "9000"]) == 0
    assert played[-1]["target"].startswith("videotestsrc")
    assert played[-1]["set"] == [("out.async", "false")]  # a flag replaces the list
    assert (played[-1]["timeout"], played[-1]["http"]) == (3, ("127.0.0.1", 9000))
    assert capsys.readouterr().err == "Settings from ./mixtape.toml: target, timeout\n"
    assert main(["run", "@mine"]) == 0  # its elements are its own: no `set` of the top level
    assert not played[-1]["set"]
    assert capsys.readouterr().err == "Settings from ./mixtape.toml: target, http, timeout\n"
    assert main(["run", QUICK, "--timeout", "5", "--set", "out.sync=false", "--http", "1"]) == 0
    assert played[-1]["timeout"] == 5
    assert capsys.readouterr().err == ""  # nothing came from the file


def test_a_script_reads_the_settings_of_a_file_too(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project / "mixtape.toml", f'target = "{QUICK}"')
    assert main(["inspect", "--json"]) == 0
    assert json.loads(capsys.readouterr().err)["warning"] == {
        "code": "config_settings",
        "message": "Settings from ./mixtape.toml: target",
    }


def test_inspect_a_named_pipeline(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(project / "mixtape.toml", f'[pipelines.quick]\ntarget = "{QUICK}"\nexpose-all = true')
    assert main(["inspect", "@quick"]) == 0
    captured = capsys.readouterr()
    assert re.search(r"^fakesrc\d+ \(fakesrc\)", captured.out, re.MULTILINE)  # expose-all
    assert captured.err == "Settings from ./mixtape.toml: target, expose-all\n"


def test_paths_are_relative_to_the_file(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    played: list[dict[str, Any]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    write(project / "players" / "mine.py", "from tests.players import Demo as Mine\n")
    write(project / "mixtape.toml", 'target = "players/mine.py:Mine"\n[run]\nedits = "e.json"')
    monkeypatch.chdir(write(project / "sub" / "x", "").parent)
    monkeypatch.syspath_prepend(str(Path(__file__).parent.parent))
    assert main(["run"]) == 0, capsys.readouterr().err
    assert played[-1]["edits"] == Path("../e.json")
    found = settings(capsys)["commands"]["run"]
    assert found["target"]["value"] == ["../players/mine.py:Mine"]
    write(user_file(project), "[run]\nedits = 'e.json'")  # not above the current folder
    (project / "mixtape.toml").unlink()
    found = settings(capsys)["commands"]["run"]
    assert found["edits"]["value"] == str(user_file(project).parent / "e.json")


def test_a_help_works_with_a_broken_file(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(project / "mixtape.toml", "[run\n")
    assert main(["run", "--help"]) == 0
    assert "--config FILE" in capsys.readouterr().out
    assert main(["config", "-h"]) == 0


def test_the_client_commands_read_no_file(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project / "mixtape.toml", "[run\n")
    assert main(["set", "8047", "nonsense"]) == 2
    assert "'nonsense' is not NAME=VALUE" in capsys.readouterr().err


# -- errors -- #


@pytest.mark.parametrize(
    ("text", "message", "hint"),
    [
        (
            "[run\n",
            "./mixtape.toml is not valid TOML: Expected ']' at the end of a table "
            "declaration (at line 1, column 5)",
            None,
        ),
        ("[run]\nhtp = 1", "unknown key 'run.htp' in ./mixtape.toml", "did you mean 'run.http'?"),
        (
            "[inspect]\nhttp = 1",
            "unknown key 'inspect.http' in ./mixtape.toml",
            "mixtape inspect has no --http",
        ),
        (
            "json = true",
            "'json' cannot be set in ./mixtape.toml",
            "a file must not change what a script reads: pass --json",
        ),
        (
            "[run]\nassistant-key = 'sk'",
            "'run.assistant-key' cannot be set in ./mixtape.toml",
            "an API key goes in MIXTAPE_ASSISTANT_KEY or the provider's own variable, never in a "
            "file",
        ),
        (
            "timeout = '3'",
            "invalid value for 'timeout' in ./mixtape.toml: it is a string, not a number",
            None,
        ),
        (
            "feature = [1]",
            "invalid value for 'feature' in ./mixtape.toml: it is a list, not a "
            "string or a list of strings",
            None,
        ),
        (
            "[run]\nhttp = 'abc'",
            "invalid value for 'run.http' in ./mixtape.toml: 'abc' is not [HOST:]PORT",
            None,
        ),
        (
            "[pipelines.x]\nhttp = 1",
            "[pipelines.x] in ./mixtape.toml has no target",
            'add one, as in target = "videotestsrc ! autovideosink"',
        ),
        (
            "[pipelines.x]\ntarget = '@y'",
            "the target of [pipelines.x] in ./mixtape.toml is another pipeline",
            "give it a pipeline description or a player class",
        ),
    ],
)
def test_a_file_error_names_the_file_and_the_key(
    project: Path, capsys: pytest.CaptureFixture[str], text: str, message: str, hint: str | None
) -> None:
    write(project / "mixtape.toml", text)
    assert error(capsys, "run", QUICK) == {"code": "config_error", "message": message, "hint": hint}


def test_a_bad_value_is_refused_by_mixtape_config_too(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project / "mixtape.toml", "[pipelines.x]\ntarget = 'a'\nhttp = 'abc'")
    assert error(capsys, "config")["message"] == (
        "invalid value for 'pipelines.x.http' in ./mixtape.toml: 'abc' is not [HOST:]PORT"
    )


def test_an_option_of_a_file_is_named_in_an_error(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project / "mixtape.toml", "[run]\nallow-host = ['box']")
    assert main(["run", QUICK]) == 2
    assert "error: run.allow-host of ./mixtape.toml needs --http" in capsys.readouterr().err


def test_an_unknown_pipeline(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert error(capsys, "run", "@demo") == {
        "code": "bad_target",
        "message": "no pipeline @demo: no config file was found",
        "hint": "mixtape config shows where it looks",
    }
    write(project / "mixtape.toml", "[pipelines.demo]\ntarget = 'a'")
    assert error(capsys, "inspect", "@dmo")["hint"] == "did you mean @demo?"
    assert error(capsys, "run", "@demo", "more")["message"] == (
        "@demo is a pipeline of the config file and takes no further words"
    )


# -- mixtape config -- #


def test_config_text(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project / "mixtape.toml", f'target = "{QUICK}"\n[pipelines.p]\ntarget = "a"\nhttp = 1')
    monkeypatch.setenv("MIXTAPE_ASSISTANT_KEY", "sk-ant-api03-abcdefghijklmnopqrstuvwxyz")
    assert main(["config"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(
        "Files (found from the current folder, and the user's):\n  ./mixtape.toml  (project)\n"
    )
    assert f"  target      {QUICK}  ./mixtape.toml target\n" in out
    assert "  threshold  50  default\n" in out
    assert "  @p  target  a  ./mixtape.toml pipelines.p.target\n" in out
    assert out.endswith("\nMIXTAPE_ASSISTANT_KEY: sk-ant-…wxyz\n")
    assert "abcdefghijklmnop" not in out
