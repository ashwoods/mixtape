"""The samples of live-changes.md: see tests/doc_samples.py."""

from tests.doc_samples import Sample, prints, run

PAGE = "live-changes.md"

SAMPLES: list[Sample] = [
    prints(PAGE, "edit", "examples/live_edit.py"),
    prints(PAGE, "tee", "examples/live_tee.py"),
    prints(PAGE, "refused", "examples/live_refused.py"),
    prints(PAGE, "history", "examples/live_history.py"),
    run(PAGE, "cli", "mixtape call 8047 undo; echo", exact=True),
    run(PAGE, "http", "127.0.0.1:8047/api/commands/insert", exact=True),
    prints(PAGE, "studio", "examples/studio.py"),
    run(PAGE, "studio-cli", "examples/studio.py:Studio > /tmp/ready", exact=True),
    run(
        PAGE,
        "see-branch",
        "videobalance saturation=0 ! mixtapesink name=grey",
        exact=True,
        elements=("mixtapesink", "videobalance"),
    ),
    run(PAGE, "cli-edits", "tee name=t ! queue name=q ", exact=True),
    prints(PAGE, "persist", "examples/live_persist.py"),
    run(PAGE, "persist-cli", "mixtape run --http 8047 --edits", exact=True),
    # the error names the file, which is in a temporary folder when the sample runs
    run(
        PAGE,
        "persist-refused",
        'mixtape run --edits /tmp/edits.json "audiotestsrc num-buffers=3',
        expect=("has the changes of another pipeline", "exit status 2"),
    ),
]
