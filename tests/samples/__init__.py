"""The samples of every page, one module per page: see tests/doc_samples.py."""

from tests.doc_samples import Sample

from . import (
    assistant,
    cli,
    features,
    graphs,
    http,
    index,
    library,
    perf,
    readme,
    troubleshooting,
    two_pipelines,
    webrtc,
)

SAMPLES: list[Sample] = [
    *readme.SAMPLES,
    *index.SAMPLES,
    *cli.SAMPLES,
    *features.SAMPLES,
    *library.SAMPLES,
    *http.SAMPLES,
    *assistant.SAMPLES,
    *perf.SAMPLES,
    *webrtc.SAMPLES,
    *two_pipelines.SAMPLES,
    *troubleshooting.SAMPLES,
    *graphs.SAMPLES,
]
