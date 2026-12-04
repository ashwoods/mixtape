"""The samples of config.md: see tests/doc_samples.py. The commands run with the config files on
(`config=True`) where they read the file of examples/config or of a folder they make; the others
read none, as every sample does. The user's folder is empty, and the keys here are made up."""

from tests.doc_samples import Sample, run

PAGE = "config.md"

SAMPLES: list[Sample] = [
    # --- a first file
    run(PAGE, "first", "^cd examples/config\nmixtape run; echo", config=True, exact=True),
    run(PAGE, "json-warning", "^cd examples/config\nmixtape run --json", config=True, exact=True),
    # --- mixtape config
    run(PAGE, "config", "^cd examples/config && mixtape config", config=True, exact=True),
    run(PAGE, "masked-key", "^MIXTAPE_ASSISTANT_KEY=sk-ant-api03-not-a-real-key-0000", exact=True),
    # --- tables and precedence
    run(PAGE, "flag-list", "^cd examples/config\nmixtape run --events", config=True, exact=True),
    # --- named pipelines
    run(PAGE, "inspect", "^cd examples/config\nmixtape inspect @tone", config=True, exact=True),
    run(PAGE, "default-pipeline", "^mkdir /tmp/default", config=True, exact=True),
    # --- where mixtape looks
    run(PAGE, "both-files", "^mkdir /tmp/both", config=True, exact=True),
    run(PAGE, "paths", "^mkdir -p /tmp/paths", config=True, exact=True),
    # --- choose the files, or none
    run(PAGE, "no-config", "^cd examples/config\nmixtape --no-config", config=True, exact=True),
    run(PAGE, "config-and-no-config", "^mixtape run --config examples/config", exact=True),
    # --- errors
    run(PAGE, "typo", "^mkdir /tmp/typo", config=True, exact=True, status=2),
    run(PAGE, "no-pipeline", "^mkdir /tmp/missing", config=True, exact=True, status=2),
    run(PAGE, "bad-value", "^mkdir /tmp/value", config=True, exact=True),
    run(PAGE, "secret", "^mkdir /tmp/secret", config=True, exact=True),
    # --- before you run a file you did not write
    run(PAGE, "serve", "^mkdir /tmp/serve", config=True, exact=True),
]
