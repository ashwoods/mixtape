"""Live changes to the topology: insert, remove, replace, branch and prune, while the pipeline
plays and while it is stopped, recorded in the history and undone."""

import asyncio
import logging
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from mixtape import Player, prop
from mixtape.events import ElementError, ModelChanged
from mixtape.exceptions import MixTapeError
from mixtape.player.history import KEPT, origin
from mixtape.spec import ElementSnapshot, HistorySpec, InsertChangeSpec, PadRef, RemoveChangeSpec

LIVE = (
    "videotestsrc name=src is-live=true ! capsfilter name=f caps=video/x-raw,width=320 "
    "! videoconvert name=conv ! fakesink name=sink sync=true"
)
NOT_LIVE = LIVE.replace("is-live=true", "is-live=false")
TEE = "videotestsrc name=src is-live=true ! tee name=t ! queue name=q ! fakesink name=sink"
PAUSED = "Change the pipeline while it plays or is stopped, not while it is paused"
BUSY = "Another change is under way"


class Quick(Player):
    edit_timeout = 0.5


def missing(*names: str) -> list[str]:
    return [
        name
        for name in names
        if subprocess.run(["gst-inspect-1.0", "--exists", name], capture_output=True).returncode
    ]


def bounded(awaitable: Any) -> Any:
    return asyncio.wait_for(awaitable, 5)


def counter(player: Player, name: str = "sink") -> Callable[[], int]:
    """The buffers the fakesink `name` got so far."""
    count = [0]
    sink = player.pipeline.get_by_name(name)
    sink.set_property("signal-handoffs", True)
    sink.connect("handoff", lambda *_: count.__setitem__(0, count[0] + 1))
    return lambda: count[0]


async def flowing(count: Callable[[], int], buffers: int = 3) -> None:
    """Wait until `buffers` more buffers reach the sink."""
    until = count() + buffers
    while count() < until:
        await asyncio.sleep(0.01)


def links(player: Player) -> set[tuple[str, str]]:
    return {(link.source, link.sink) for link in player.graph().links}


def topology(player: Player) -> tuple[set[str], set[tuple[str, str]]]:
    """The elements and their links, without the caps that flow."""
    return set(player.graph().nodes), links(player)


def labels(player: Player) -> list[str]:
    return [change.label for change in player.history.changes]


def plain(history: HistorySpec) -> None:
    """The history is plain data: it goes to JSON and back unchanged."""
    assert HistorySpec.model_validate(history.model_dump(mode="json")) == history


def undrained(Gst: Any, player: Player, name: str) -> None:
    """The element `name` drops the EOS sent into it: it never drains."""
    player.pipeline.get_by_name(name).get_static_pad("sink").add_probe(
        Gst.PadProbeType.EVENT_DOWNSTREAM,
        lambda pad, info: (
            Gst.PadProbeReturn.DROP
            if info.get_event().type == Gst.EventType.EOS
            else Gst.PadProbeReturn.OK
        ),
    )


async def editing(player: Player) -> None:
    """Wait until a change is under way."""
    while player.unavailable().get("insert") != BUSY:
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
@pytest.mark.parametrize("description", [LIVE, NOT_LIVE], ids=["live", "not-live"])
async def test_insert_and_remove_while_playing(Gst: Any, description: str) -> None:
    async with Player.from_description(description) as player:
        count = counter(player)
        stream = player.events()
        await bounded(player.play())
        await bounded(flowing(count))
        keys = await bounded(
            player.invoke("insert", element="videoflip method=clockwise name=flip", after="f")
        )
        assert keys == ["flip"]
        assert {("f", "flip"), ("flip", "conv")} <= links(player)
        await bounded(flowing(count))
        assert player.get("flip.method") == "clockwise"  # named: exposed

        async def model_changed() -> ModelChanged:
            async for event in stream:
                if isinstance(event, ModelChanged) and "flip" in event.model.elements:
                    return event
            raise AssertionError("no ModelChanged")

        await bounded(model_changed())

        await bounded(player.invoke("remove", element="flip"))
        assert ("f", "conv") in links(player)
        assert player.pipeline.get_by_name("flip") is None
        await bounded(flowing(count))
        assert labels(player) == ["insert flip after f", "remove flip"]
        assert player.error is None and player.state == Gst.State.PLAYING
        plain(player.history)
    assert not [e async for e in stream if isinstance(e, ElementError)]


@pytest.mark.asyncio
async def test_an_insert_after_a_queue_waits_for_caps_it_accepts(Gst: Any) -> None:
    # videotestsrc's first format, which fakesink took, is one videoflip does not take: the
    # queue would push it into videoflip and fail the stream with not-negotiated
    async with Player.from_description(TEE) as player:
        count = counter(player)
        await bounded(player.play())
        await bounded(flowing(count))
        caps = player.pipeline.get_by_name("q").get_static_pad("src").get_current_caps()
        flip = Gst.ElementFactory.make("videoflip", None)
        assert not flip.get_static_pad("sink").query_accept_caps(caps)
        await bounded(player.insert("videoflip name=flip", after="q"))
        await bounded(flowing(count))
        assert player.error is None


@pytest.mark.asyncio
async def test_undo_and_redo_insert_remove_and_replace_while_playing(Gst: Any) -> None:
    async with Player.from_description(LIVE) as player:
        count = counter(player)
        await bounded(player.play())
        await bounded(player.insert("videoflip name=flip", after="f"))
        insert = player.history.changes[0]
        assert insert == InsertChangeSpec(
            label="insert flip after f",
            upstream=PadRef(element="f", pad="src"),
            downstream=PadRef(element="conv", pad="sink"),
            elements=[
                ElementSnapshot(factory="videoflip", name="flip", sink_pad="sink", src_pad="src")
            ],
        )
        await player.set("flip.method", "vertical-flip")
        assert await bounded(player.undo()) == "set flip.method"
        assert await bounded(player.undo()) == "insert flip after f"
        assert ("f", "conv") in links(player)
        await bounded(flowing(count))
        assert await bounded(player.redo()) == "insert flip after f"
        assert await bounded(player.redo()) == "set flip.method"
        assert ("f", "flip") in links(player)
        await bounded(flowing(count))

        await bounded(player.remove("flip"))
        remove = player.history.changes[-1]
        assert isinstance(remove, RemoveChangeSpec)
        assert remove.elements[0].properties["method"] == "vertical-flip"
        assert await bounded(player.undo()) == "remove flip"
        assert player.get("flip.method") == "vertical-flip"  # its old name and value
        assert {("f", "flip"), ("flip", "conv")} <= links(player)
        await bounded(flowing(count))
        assert await bounded(player.redo()) == "remove flip"
        assert ("f", "conv") in links(player)
        await bounded(player.undo())

        assert await bounded(player.replace("flip", by="videobalance name=bal")) == ["bal"]
        assert labels(player)[-1] == "replace flip by bal"
        assert {("f", "bal"), ("bal", "conv")} <= links(player)
        await bounded(flowing(count))
        assert await bounded(player.undo()) == "replace flip by bal"
        assert {("f", "flip"), ("flip", "conv")} <= links(player)
        assert player.get("flip.method") == "vertical-flip"
        await bounded(flowing(count))
        assert await bounded(player.redo()) == "replace flip by bal"
        assert ("f", "bal") in links(player)
        await bounded(flowing(count))
        assert player.error is None
        plain(player.history)


@pytest.mark.asyncio
async def test_replace_a_queue_while_playing(Gst: Any) -> None:
    description = "videotestsrc name=src is-live=true ! queue name=q ! fakesink name=sink sync=true"
    async with Player.from_description(description) as player:
        count = counter(player)
        await bounded(player.play())
        await bounded(flowing(count))
        await bounded(player.replace("q", by="queue name=q max-size-buffers=5"))  # its name
        assert {("src", "q"), ("q", "sink")} <= links(player)
        assert player.get("q.max-size-buffers") == 5
        await bounded(flowing(count))
        await bounded(player.undo())
        assert player.get("q.max-size-buffers") == 200
        await bounded(flowing(count))
        await bounded(player.redo())
        assert player.get("q.max-size-buffers") == 5
        await bounded(flowing(count))
        assert player.error is None


@pytest.mark.asyncio
@pytest.mark.skipif(bool(missing("x264enc")), reason="needs x264enc")
async def test_replace_an_encoder_while_playing(Gst: Any) -> None:
    description = (
        "videotestsrc is-live=true ! video/x-raw,width=160,height=120 ! x264enc name=enc "
        "tune=zerolatency ! fakesink name=sink"
    )
    async with Player.from_description(description) as player:
        count = counter(player)
        await bounded(player.play())
        await bounded(flowing(count))
        by = "x264enc tune=zerolatency bitrate=300 name=enc"
        assert await bounded(player.replace("enc", by=by)) == ["enc"]
        await bounded(flowing(count))
        assert player.get("enc.bitrate") == 300 and player.error is None
        await bounded(player.undo())
        await bounded(flowing(count))
        assert player.get("enc.bitrate") == 2048 and player.error is None


@pytest.mark.asyncio
async def test_branch_and_prune_a_tee(Gst: Any) -> None:
    async with Player.from_description(TEE) as player:
        count = counter(player)
        await bounded(player.play())
        keys = await bounded(player.branch("t", "queue name=bq ! fakesink name=bsink"))
        assert keys == ["bq", "bsink"]
        assert labels(player) == ["branch t: bq ! bsink"]
        branched = counter(player, "bsink")
        await bounded(flowing(branched))
        await bounded(player.prune("bq"))
        assert labels(player)[-1] == "prune bq"
        assert player.pipeline.get_by_name("bq") is None
        assert [p.get_name() for p in player.pipeline.get_by_name("t").srcpads] == ["src_0"]
        await bounded(flowing(count))
        await bounded(player.undo())  # the branch again, on a new pad
        assert ("t", "bq") in links(player)
        await bounded(flowing(counter(player, "bsink")))
        await bounded(player.undo())
        assert player.pipeline.get_by_name("bq") is None and player.error is None
        await bounded(flowing(count))
        plain(player.history)


@pytest.mark.asyncio
@pytest.mark.skipif(bool(missing("x264enc", "mp4mux")), reason="needs x264enc and mp4mux")
async def test_pruning_a_recording_finishes_its_file(Gst: Any, tmp_path: Path) -> None:
    path = tmp_path / "branch.mp4"
    async with Player.from_description(TEE) as player:
        await bounded(player.play())
        recording = f"queue name=rq ! x264enc tune=zerolatency ! mp4mux ! filesink location={path}"
        await bounded(player.branch("t", recording))
        await asyncio.sleep(0.3)
        await bounded(player.prune("rq"))
        assert player.error is None
    reader = Player.from_description(f"filesrc location={path} ! qtdemux ! fakesink")
    async with reader:
        await bounded(reader.play_until_eos())  # a file without its moov fails to demux


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["null", "ready"])
async def test_a_stopped_pipeline_links_at_once(Gst: Any, state: str) -> None:
    async with Player.from_description(LIVE) as player:
        await bounded(player.play())
        await bounded(player.stop() if state == "null" else player.ready())
        assert player.state == Gst.State.NULL if state == "null" else Gst.State.READY
        await bounded(player.insert("videoflip name=flip", after="f"))
        flip = player.pipeline.get_by_name("flip")
        assert flip.get_state(0)[1] == player.state  # synced with its parent
        await bounded(player.replace("flip", by="videobalance name=bal"))
        await bounded(player.remove("bal"))
        assert ("f", "conv") in links(player)
        assert labels(player) == ["insert flip after f", "replace flip by bal", "remove bal"]
        count = counter(player)
        await bounded(player.play())
        await bounded(flowing(count))


# -- refused: nothing changes -- #


class Aliased(Player):
    description = LIVE
    method = prop("flip.method")


async def refused(player: Player, call: Any, reason: str) -> None:
    shape, history = topology(player), player.history
    with pytest.raises(MixTapeError, match=reason):
        await bounded(call)
    assert topology(player) == shape and player.history == history


@pytest.mark.asyncio
async def test_paused_is_refused(Gst: Any) -> None:
    async with Player.from_description(LIVE) as player:
        await bounded(player.pause())
        assert player.unavailable()["insert"] == PAUSED
        await refused(player, player.invoke("insert", element="videoflip", after="f"), PAUSED)
        await refused(player, player.insert("videoflip", after="f"), PAUSED)


@pytest.mark.asyncio
async def test_caps_the_chain_cannot_take_are_refused(Gst: Any) -> None:
    async with Player.from_description(LIVE) as player:
        await bounded(player.play())
        await bounded(flowing(counter(player)))
        call = player.insert("audioconvert", after="f")
        await refused(player, call, "f cannot link to audioconvert0: they have no caps in common")


@pytest.mark.asyncio
async def test_only_elements_with_one_input_and_one_output_are_taken_out(Gst: Any) -> None:
    async with Player.from_description(TEE) as player:
        reason = "does not have one input and one output"
        await refused(player, player.remove("t"), f"t {reason}")
        await refused(player, player.remove("src"), f"src {reason}")
        await refused(player, player.insert("fakesink", after="t"), "not a chain")


@pytest.mark.asyncio
async def test_the_target_of_an_alias_is_not_taken_out(Gst: Any) -> None:
    description = LIVE.replace("videoconvert", "videoflip name=flip ! videoconvert")
    async with Aliased.from_description(description) as player:
        reason = "flip is the target of the property 'method'"
        await refused(player, player.remove("flip"), reason)
        await refused(player, player.replace("flip", by="videobalance"), reason)


@pytest.mark.asyncio
async def test_the_graph_says_which_edits_each_element_allows(Gst: Any) -> None:
    description = TEE.replace("! tee", "! videoflip name=flip ! identity name=id ! tee")
    async with Aliased.from_description(description) as player:
        edits = {key: node.edits for key, node in player.graph().nodes.items()}
        assert edits == {
            "src": ["insert"],
            "flip": ["insert"],  # the target of an alias stays
            "id": ["insert", "remove", "replace"],
            "t": ["insert", "branch"],
            "q": ["insert", "remove", "replace", "prune"],
            "sink": [],
        }


@pytest.mark.asyncio
async def test_a_branch_that_loops_back_to_its_tee_cannot_be_pruned(Gst: Any) -> None:
    loop = "tee name=t ! queue name=q ! identity name=i ! t."
    async with Player.from_description(loop) as player:
        assert player.graph().nodes["q"].edits == ["insert", "remove", "replace"]
        await refused(player, player.prune("q"), "q does not lead to a sink")


@pytest.mark.asyncio
async def test_a_name_the_bin_has_is_refused(Gst: Any) -> None:
    async with Player.from_description(LIVE) as player:
        reason = "has an element named 'conv' already"
        await refused(player, player.insert("videoflip name=conv", after="f"), reason)


@pytest.mark.asyncio
async def test_prune_of_an_element_off_a_tee_is_refused(Gst: Any) -> None:
    async with Player.from_description(LIVE) as player:
        await refused(player, player.prune("conv"), "is not on a pad of a tee")


@pytest.mark.asyncio
async def test_branch_refusals(Gst: Any) -> None:
    async with Player.from_description(TEE) as player:
        count = counter(player)
        await bounded(player.play())
        await refused(player, player.branch("q", "fakesink"), "q has no pads to request")
        await refused(player, player.branch("t", "queue"), "not a chain of elements that ends")
        call = player.branch("t", "audioconvert name=ac ! fakesink")
        await refused(player, call, "t cannot link to ac: they have no caps in common")
        assert [p.get_name() for p in player.pipeline.get_by_name("t").srcpads] == ["src_0"]
        await bounded(flowing(count))
        assert player.state == Gst.State.PLAYING and player.error is None


@pytest.mark.asyncio
async def test_a_link_that_cannot_be_made_is_refused_before_the_drain(Gst: Any) -> None:
    description = (
        "videotestsrc is-live=true ! capsfilter name=rgb caps=video/x-raw,format=RGB "
        "! videoconvert name=c ! capsfilter name=i420 caps=video/x-raw,format=I420 "
        "! fakesink name=sink"
    )
    async with Player.from_description(description) as player:
        count = counter(player)
        await bounded(player.play())
        await bounded(flowing(count))
        reason = "rgb cannot link to i420: they have no caps in common"
        await refused(player, player.remove("c"), reason)
        await bounded(flowing(count))
        assert player.state == Gst.State.PLAYING and player.error is None


@pytest.mark.asyncio
@pytest.mark.skipif(bool(missing("x264enc", "avdec_h264")), reason="needs x264enc, avdec_h264")
async def test_caps_upstream_does_not_switch_to_are_refused_in_the_end(Gst: Any) -> None:
    # avdec_h264 says it could make RGB, but it does not switch to it
    description = (
        "videotestsrc is-live=true ! video/x-raw,width=160,height=120 ! x264enc "
        "tune=zerolatency ! avdec_h264 ! queue name=q ! fakesink name=sink"
    )
    async with Quick.from_description(description) as player:
        count = counter(player)
        await bounded(player.play())
        await bounded(flowing(count))
        call = player.insert("capsfilter name=cf caps=video/x-raw,format=RGB", after="q")
        await refused(player, call, r"cf does not accept video/x-raw.* and q did not switch")
        await bounded(flowing(count))
        assert player.state == Gst.State.PLAYING and player.error is None


@pytest.mark.asyncio
@pytest.mark.skipif(bool(missing("x264enc", "avdec_h264")), reason="needs x264enc, avdec_h264")
async def test_a_remove_upstream_does_not_switch_for_is_put_back(Gst: Any) -> None:
    description = (
        "videotestsrc is-live=true ! video/x-raw,width=160,height=120 ! x264enc "
        "tune=zerolatency ! avdec_h264 ! queue name=q ! videoconvert name=c "
        "! capsfilter name=rgb caps=video/x-raw,format=RGB ! fakesink name=sink"
    )
    async with Quick.from_description(description) as player:
        count = counter(player)
        await bounded(player.play())
        await bounded(flowing(count))
        await refused(player, player.remove("c"), r"rgb does not accept .* and q did not switch")
        assert {("q", "c"), ("c", "rgb")} <= links(player)
        await bounded(flowing(count))
        assert player.state == Gst.State.PLAYING and player.error is None


@pytest.mark.asyncio
async def test_a_pending_state_change_is_refused(Gst: Any) -> None:
    async with Player.from_description("appsrc name=src ! fakesink") as player:  # no preroll
        play = asyncio.create_task(player.play())
        while player.pending == Gst.State.VOID_PENDING:
            await asyncio.sleep(0.01)
        await refused(player, player.insert("identity", after="src"), PAUSED)
        await bounded(player.stop())
        with pytest.raises(MixTapeError):
            await bounded(play)


@pytest.mark.asyncio
async def test_an_element_inside_a_decoder_is_refused(Gst: Any) -> None:
    description = "audiotestsrc is-live=true ! wavenc ! decodebin name=dec ! fakesink name=sink"
    async with Player.from_description(description) as player:
        await bounded(player.play())
        await bounded(flowing(counter(player)))
        dec = player.pipeline.get_by_name("dec")
        key = next(k for k, e in player.element_keys().items() if e.get_parent() == dec)
        reason = f"{key} is not one of the elements of the description"
        await refused(player, player.remove(key), reason)
        await refused(player, player.insert("identity", after=key), reason)


# -- a drain that does not end -- #


@pytest.mark.asyncio
async def test_a_drain_past_the_timeout_switches_anyway(
    Gst: Any, caplog: pytest.LogCaptureFixture
) -> None:
    async with Quick.from_description(LIVE) as player:
        count = counter(player)
        await bounded(player.play())
        await bounded(player.insert("videoflip name=flip", after="f"))
        undrained(Gst, player, "flip")
        remove = asyncio.create_task(player.remove("flip"))
        await bounded(editing(player))
        with pytest.raises(MixTapeError, match=BUSY):
            await player.insert("identity", after="f")
        with caplog.at_level(logging.WARNING, logger="mixtape.player"):
            await bounded(remove)
        assert "flip did not drain within 0.5 s: switching anyway" in caplog.text
        assert ("f", "conv") in links(player)
        await bounded(flowing(count))
        assert labels(player) == ["insert flip after f", "remove flip"]
        assert player.error is None


@pytest.mark.asyncio
async def test_a_set_while_an_undo_waits_stays_applied(Gst: Any) -> None:
    async with Quick.from_description(LIVE) as player:
        await bounded(player.play())
        await bounded(player.insert("videoflip name=flip", after="f"))
        undrained(Gst, player, "flip")
        undo = asyncio.create_task(player.undo())
        await bounded(editing(player))
        await player.set("src.pattern", "ball")
        assert await bounded(undo) == "insert flip after f"
        assert labels(player) == ["set src.pattern", "insert flip after f"]
        assert player.history.position == 1 and player.get("src.pattern") == "ball"
        assert await bounded(player.redo()) == "insert flip after f"
        assert player.history.position == 2 and ("f", "flip") in links(player)


@pytest.mark.asyncio
async def test_revert_keeps_a_change_someone_else_built_on(Gst: Any) -> None:
    async with Player.from_description(LIVE) as player:
        await bounded(player.play())
        token = origin.set("assistant")
        try:
            await bounded(player.insert("videoflip name=flip", after="f"))
            await player.set("src.pattern", "ball")
            await player.set("flip.method", "vertical-flip")
        finally:
            origin.reset(token)
        await player.set("flip.method", "clockwise")
        assert await bounded(player.revert("assistant")) == [
            {"label": "set flip.method", "error": KEPT},
            {"label": "set src.pattern"},
            {"label": "insert flip after f", "error": KEPT},
        ]
        assert labels(player) == ["insert flip after f", "set flip.method", "set flip.method"]
        assert player.get("flip.method") == "clockwise" and player.get("src.pattern") == "smpte"
        assert await bounded(player.undo()) == "set flip.method"
        assert player.get("flip.method") == "vertical-flip"
        assert await bounded(player.undo()) == "set flip.method"
        assert await bounded(player.undo()) == "insert flip after f"
        assert player.pipeline.get_by_name("flip") is None


# -- sometimes pads -- #


@pytest.mark.asyncio
async def test_an_element_after_a_decoder_stays_on_every_play(Gst: Any) -> None:
    description = (
        "audiotestsrc is-live=true ! wavenc ! decodebin name=dec ! queue name=q "
        "! fakesink name=sink"
    )
    async with Player.from_description(description) as player:
        count = counter(player)
        await bounded(player.play())
        await bounded(flowing(count))
        await bounded(player.insert("volume name=vol", after="dec"))
        inserted = [0]
        vol = player.pipeline.get_by_name("vol")
        vol.get_static_pad("src").add_probe(
            Gst.PadProbeType.BUFFER, lambda *_: inserted.__setitem__(0, 1) or Gst.PadProbeReturn.OK
        )
        await bounded(player.stop())
        await bounded(player.play())
        inserted[0] = 0
        await bounded(flowing(count))
        assert inserted[0] == 1  # through vol: the decoder's new pad linked to it
        assert ("vol", "q") in links(player) and player.error is None
