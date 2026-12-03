"""The samples of live-changes.md: see tests/doc_samples.py."""

from tests.doc_samples import Sample, prints, run

PAGE = "live-changes.md"

SAMPLES: list[Sample] = [
    prints(PAGE, "edit", "examples/live_edit.py"),
    prints(PAGE, "tee", "examples/live_tee.py"),
    prints(PAGE, "refused", "examples/live_refused.py"),
    prints(PAGE, "history", "examples/live_history.py"),
    run(PAGE, "cli", "mixtape call 8047 insert", exact=True),
    run(PAGE, "http", "127.0.0.1:8047/api/commands/insert", exact=True),
]
