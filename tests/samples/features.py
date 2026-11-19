"""The samples of features.md: see tests/doc_samples.py."""

from tests.doc_samples import Sample, run

PAGE = "features.md"

SAMPLES: list[Sample] = [
    # the last command is the one that sets the status of the loop
    run(PAGE, "options", "^for f in leaks perf tracers", status=2, exact=True),
]
