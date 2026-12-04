"""Run the commands in the documentation and check the output it shows: see
tests/doc_samples.py for the rules, and tests/samples/ for the samples of each page."""

from collections import Counter
from pathlib import Path

import pytest

from tests.doc_samples import (
    BLOCKS,
    AUTO,
    Block,
    Sample,
    expected_statuses,
    inline_output,
    matching,
    run_command,
    shown_block,
    programs_with_output,
    shown_output,
    skip_unless_available,
)
from tests.flaky import Timing, timing
from tests.graphs import mermaid
from tests.samples import SAMPLES

SAMPLES_BY_ID = {s.id: s for s in SAMPLES}
assert len(SAMPLES_BY_ID) == len(SAMPLES), "two samples have the same id"


# the samples of these pages run one after another on one xdist worker (`--dist loadgroup`):
# the x264 encodes of perf.md would make each other slow
SERIAL = {"perf.md": "perf"}


def param(s: Sample) -> object:
    """A sample as a test, with its time limit: pytest-timeout arms its timer before the test
    runs, so the marker has to be here."""
    marks = [pytest.mark.timeout(s.timeout + 30)]
    if s.page in SERIAL:
        marks.append(pytest.mark.xdist_group(SERIAL[s.page]))
    if s.flaky:
        marks.append(pytest.mark.flaky(reason=s.flaky))
    elif s.hangs and s.exact:  # a server, whose first lines are on the page
        marks.append(pytest.mark.flaky(reason=f"a server has {s.timeout} s to start"))
    return pytest.param(s, id=s.id, marks=marks)


def test_every_block_is_covered() -> None:
    problems = []
    own: dict[Block, list[Sample]] = {}  # block -> the samples that match it
    shown: dict[Block, list[Sample]] = {}  # output block -> the run samples that show it
    printing = programs_with_output()
    for sample in SAMPLES:
        if sample.kind == "prints":  # its output is in the program, see test_sample
            if (sample.page, sample.contains) not in printing:
                problems.append(f"{sample.id}: {sample.page} shows no `# >` lines of it")
            continue
        found = matching(sample)
        if len(found) != 1:
            problems.append(
                f"{sample.id}: {sample.contains!r} matches"
                f" {len(found)} {sample.shown_category} blocks"
            )
            continue
        if sample.kind == "run":
            own.setdefault(found[0], []).append(sample)
            block = shown_block(sample)
            if block:
                shown.setdefault(block, []).append(sample)
            elif sample.shows not in (None, AUTO):
                problems.append(
                    f"{sample.id}: shows={sample.shows!r} matches no single output block"
                )
        else:
            own.setdefault(found[0], []).append(sample)
    for page, program in sorted(printing):
        ids = [
            s.id for s in SAMPLES if s.kind == "prints" and (s.page, s.contains) == (page, program)
        ]
        if len(ids) != 1:
            problems.append(
                f"{page} shows the `# >` lines of {program}: it needs one prints sample, has {ids}"
            )
    for block in BLOCKS:
        if block.category == "example":
            continue
        mine, showing = own.get(block, []), shown.get(block, [])
        if len(mine) + bool(showing) == 0:
            problems.append(
                f"{block.where}: this {block.category} block has no sample in tests/samples/"
            )
        elif len(mine) + bool(showing) > 1:
            problems.append(
                f"{block.where}: this {block.category} block has"
                f" several samples: {[s.id for s in mine + showing]}"
            )
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize(
    "sample",
    [param(s) for s in SAMPLES if s.kind in ("run", "output")],
)
def test_sample(sample: Sample, tmp_path: Path) -> None:
    skip_unless_available(sample)
    shown = shown_block(sample)
    # the page first, strictly: a bound on a number it states holds for the page, not the machine
    for text in sample.expect:
        if shown:
            assert text in shown.text, f"{text!r} is not in {shown.where}"
    if sample.check and sample.check_shown:
        assert shown, f"{sample.id}: no output block to check"
        try:
            sample.check(shown.text)
        except Timing as error:
            raise AssertionError(f"{shown.where}: {error}") from None
    command = sample.command or matching(sample)[0].text
    out, status, timed_out = run_command(command, tmp_path, sample.timeout, config=sample.config)
    if timed_out and not sample.hangs:
        raise Timing(f"ran over its {sample.timeout} s\n{out}")
    assert timed_out == sample.hangs, f"timed_out={timed_out}:\n{out}"
    if sample.hangs and sample.exact:  # it had its timeout to print what it says on starting
        timing(out.strip(), f"printed nothing in its {sample.timeout} s")
    ran_out = bool(sample.out_of_time) and sample.out_of_time in out
    timing(not ran_out, f"it printed {sample.out_of_time!r}\n{out}")
    if not sample.hangs:
        assert status in expected_statuses(sample), f"exit status {status}:\n{out}"
    for text in sample.expect:
        assert text in out, f"{text!r} is not in the real output:\n{out}"
    if sample.exact:
        assert shown, f"{sample.id}: no output block to compare with"
        assert out.strip() == shown.text.strip(), f"differs from {shown.where}:\n{out}"
    if sample.check:
        sample.check(out)


@pytest.mark.parametrize(
    "sample",
    [param(s) for s in SAMPLES if s.kind == "prints"],
)
def test_prints(sample: Sample, tmp_path: Path) -> None:
    expected = inline_output(sample.contains)
    # what the page shows is checked even where the program cannot run
    assert Counter(shown_output(sample.page, sample.contains)) == Counter(expected), (
        f"{sample.page} must include every section with a `# >` line of {sample.contains}"
    )
    skip_unless_available(sample)
    out, status, timed_out = run_command(sample.command, tmp_path, sample.timeout)
    assert not timed_out and status == 0, f"exit status {status}:\n{out}"
    assert out.splitlines() == expected, f"{sample.contains} prints, not its `# >` lines:\n{out}"


@pytest.mark.parametrize("sample", [s for s in SAMPLES if s.kind == "graph"], ids=lambda s: s.id)
def test_graph(sample: Sample) -> None:
    skip_unless_available(sample)
    block = matching(sample)[0]
    made = mermaid(sample.name, sample.pipelines, sample.links, sample.direction)
    assert block.text == made, (
        f"{block.where}: the graph is not the pipeline's; `python -m tests.graphs` writes:\n{made}"
    )


def test_samples_say_why_they_are_not_run() -> None:
    assert [s.id for s in SAMPLES if s.kind == "not-run" and not s.why] == []


def test_the_machines_own_lines_are_dropped(tmp_path: Path) -> None:
    """VideoToolbox on GitHub's macOS runners prints a line of its own to stderr: it is not the
    command's output, but a line that only contains it is."""
    noise = "IOServiceMatchingfailed for: AppleM2ScalerParavirtDriver"
    command = f"echo a; echo '{noise}' >&2; echo b; echo 'c {noise}'"
    out, status, timed_out = run_command(command, tmp_path, 10)
    assert (out, status, timed_out) == (f"a\nb\nc {noise}\n", 0, False)
