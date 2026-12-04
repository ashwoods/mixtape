"""The supervisor files of docs/live-changes.md: they parse, and have the keys the page explains."""

import configparser
import plistlib
import shlex

from tests.examples import EXAMPLES


def test_the_systemd_unit_restarts_after_a_crash_only() -> None:
    unit = configparser.ConfigParser(interpolation=None)
    unit.read(EXAMPLES / "supervisor" / "mixtape.service")
    service = unit["Service"]  # configparser lower-cases the keys
    assert service["restart"] == "on-abnormal"
    assert service["restartpreventexitstatus"] == "2"
    command = shlex.split(service["execstart"])
    assert command[1:2] == ["run"]
    assert command[command.index("--edits") + 1] == "/var/lib/mixtape/edits.json"
    assert service["statedirectory"] == "mixtape"


def test_the_launchd_job_restarts_after_a_crash_only() -> None:
    with open(EXAMPLES / "supervisor" / "com.example.mixtape.plist", "rb") as file:
        job = plistlib.load(file)
    assert job["KeepAlive"] == {"Crashed": True}
    arguments = job["ProgramArguments"]
    assert arguments[1] == "run"
    assert "--edits" in arguments
