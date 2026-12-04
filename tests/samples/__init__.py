"""The samples of every page, one module per page: see tests/doc_samples.py."""

from tests.doc_samples import Sample

from . import (
    assistant,
    cli,
    config,
    features,
    graphs,
    http,
    index,
    library,
    live_changes,
    perf,
    preview,
    readme,
    troubleshooting,
    two_pipelines,
    webrtc,
)

SAMPLES: list[Sample] = [
    *readme.SAMPLES,
    *index.SAMPLES,
    *cli.SAMPLES,
    *config.SAMPLES,
    *features.SAMPLES,
    *library.SAMPLES,
    *live_changes.SAMPLES,
    *http.SAMPLES,
    *assistant.SAMPLES,
    *perf.SAMPLES,
    *preview.SAMPLES,
    *webrtc.SAMPLES,
    *two_pipelines.SAMPLES,
    *troubleshooting.SAMPLES,
    *graphs.SAMPLES,
]
