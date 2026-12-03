"""Live changes to a player's topology: a chain of elements put between two linked pads,
taken out or swapped for another, and branches of a tee added or pruned.

In NULL or READY, at the EOS or after an error, a change links the pads at once. While the
pipeline plays it changes them in pad probes, on the streaming threads: an insert when the
upstream pad is idle, and a change that takes elements out once they drained, after an EOS
sent into them reached their end. A probe callback only links and starts elements; the loop
waits for it, and stops and removes the elements taken out.

Every change is checked before anything changes, and recorded in the player's history with
what undoing and redoing it needs: the elements as plain data and the pads by name."""

import asyncio
import contextlib
import logging
import threading
from collections.abc import AsyncIterator, Callable
from itertools import pairwise
from typing import TYPE_CHECKING, Any, NamedTuple

import gi

gi.require_version("Gst", "1.0")
from gi.repository import GLib, GObject, Gst
from pydantic import ValidationError

from .. import hints
from ..exceptions import CommandError, InvalidValueError, UnknownNameError
from ..model import codec_for, exposed_props, factory_name, in_plain_bins, is_named
from ..spec import (
    BranchChangeSpec,
    EditChangeSpec,
    ElementSnapshot,
    InsertChangeSpec,
    PadRef,
    PruneChangeSpec,
    RemoveChangeSpec,
    ReplaceChangeSpec,
)
from .history import origin
from .util import _retrying

if TYPE_CHECKING:
    from . import Player

logger = logging.getLogger("mixtape.player")  # the player's: the CLI filters on its name

PAUSED = "Change the pipeline while it plays or is stopped, not while it is paused"
BUSY = "Another change is under way"


class _Link(NamedTuple):
    """An element of a chain, with the pad the data comes in by and the one it leaves by:
    None for a sink."""

    element: Gst.Element
    sink: Gst.Pad
    src: Gst.Pad | None


def _sink_pads(element: Gst.Element) -> list[Gst.Pad]:
    return _retrying(element.iterate_sink_pads)


def _src_pads(element: Gst.Element) -> list[Gst.Pad]:
    return _retrying(element.iterate_src_pads)


def _one_in_one_out(element: Gst.Element) -> bool:
    """Whether the element has one sink pad and one src pad, always: no tee, muxer, source,
    sink or decoder that makes its pads as it goes."""
    templates = element.get_pad_template_list()
    always = Gst.PadPresence.ALWAYS
    return len(templates) == 2 and {(t.direction, t.presence) for t in templates} == {
        (Gst.PadDirection.SINK, always),
        (Gst.PadDirection.SRC, always),
    }


def _is_sink(element: Gst.Element) -> bool:
    return not _src_pads(element) and not any(
        t.direction == Gst.PadDirection.SRC for t in element.get_pad_template_list()
    )


def _request_template(element: Gst.Element) -> Gst.PadTemplate | None:
    """The src pad template a tee requests its pads from, None for an element without one."""
    return next(
        (
            t
            for t in element.get_pad_template_list()
            if t.direction == Gst.PadDirection.SRC and t.presence == Gst.PadPresence.REQUEST
        ),
        None,
    )


def _text(chain: list[_Link]) -> str:
    """The chain for a label: each element by its name when it has one, else its factory."""
    return " ! ".join(
        e.get_name() if is_named(e) else factory_name(e) for e in (link.element for link in chain)
    )


def _pad(element: Gst.Element, name: str) -> Gst.Pad:
    """The pad `name` of `element`, requested when it has none of that name."""
    pad = element.get_static_pad(name) or element.request_pad_simple(name)
    if pad is None:
        raise CommandError(f"{element.get_name()} has no pad {name!r}")
    return pad


def _owner(pad: Gst.Pad) -> str:
    """The name of the element of `pad`, or of the bin of the ghost pad it is the inside of."""
    parent = pad.get_parent()
    if isinstance(parent, Gst.GhostPad):
        parent = parent.get_parent()
    return parent.get_name() if parent is not None else pad.get_name()


def _join(src: Gst.Pad | None, sink: Gst.Pad) -> None:
    """Link the pads, or raise `CommandError`. `Pad.link` raises a bare `Gst.LinkError`."""
    if src is None:
        raise CommandError(f"{_owner(sink)} has nothing to link to")
    ret = src.link_full(sink, Gst.PadLinkCheck.DEFAULT)
    if ret != Gst.PadLinkReturn.OK:
        raise CommandError(f"{_owner(src)} did not link to {_owner(sink)}: {ret.value_nick}")


def _linkable(src: Gst.Pad, sink: Gst.Pad, name: str | None = None) -> None:
    """Refuse pads with no caps in common, `src` by `name` if given, before anything changes:
    a link that fails in a probe leaves the stream as it was, but a drain spent."""
    if not src.query_caps(None).can_intersect(sink.query_caps(None)):
        raise CommandError(
            f"{name or _owner(src)} cannot link to {_owner(sink)}: they have no caps in common"
        )


def _check_links(upstream: Gst.Pad, chain: list[_Link], downstream: Gst.Pad) -> None:
    """Refuse a chain, or none, that cannot link between `upstream` and `downstream`."""
    if not chain:
        _linkable(upstream, downstream)
        return
    _linkable(upstream, chain[0].sink)
    last = chain[-1].src
    assert last is not None  # one input and one output
    _linkable(last, downstream)


def _check_tee(tee: Gst.Element, chain: list[_Link]) -> None:
    """Refuse a branch that cannot take what comes into `tee`."""
    sink = tee.get_static_pad("sink")
    feed = sink.get_peer() if sink is not None else None
    if feed is not None:
        _linkable(feed, chain[0].sink, tee.get_name())


def _adopt(holder: Gst.Bin | None, chain: list[_Link], bin: Gst.Bin) -> None:
    """Move the chain from its holder, or from no bin, into `bin`, linked as it was."""
    pairs = [(a.src, b.sink) for a, b in pairwise(chain)]
    for link in chain:
        if holder is not None and link.element.get_parent() == holder:
            holder.remove(link.element)
        if link.element.get_parent() != bin:
            bin.add(link.element)
    for src, sink in pairs:
        if src is not None and src.get_peer() != sink:
            _join(src, sink)


def _drop(chain: list[_Link]) -> None:
    """Stop the elements of `chain` and take them out of their bin, if any."""
    for link in chain:
        link.element.set_state(Gst.State.NULL)
        if (parent := link.element.get_parent()) is not None:
            parent.remove(link.element)


def _ref(pad: Gst.Pad) -> PadRef:
    """A pad by its element's name, or by no element for the inside of its bin's ghost pad."""
    parent = pad.get_parent()
    if isinstance(parent, Gst.GhostPad):
        return PadRef(element=None, pad=parent.get_name())
    return PadRef(element=parent.get_name(), pad=pad.get_name())


def _child(bin: Gst.Bin, name: str) -> Gst.Element:
    found = next((e for e in _retrying(bin.iterate_elements) if e.get_name() == name), None)
    if found is None:
        raise CommandError(f"No element {name!r} any more")
    return found


def _find(bin: Gst.Bin, ref: PadRef) -> Gst.Pad:
    if ref.element is None:
        ghost = bin.get_static_pad(ref.pad)
        if not isinstance(ghost, Gst.GhostPad):
            raise CommandError(f"{bin.get_name()} has no ghost pad {ref.pad!r} any more")
        return ghost.get_internal()
    pad = _child(bin, ref.element).get_static_pad(ref.pad)
    if pad is None:
        raise CommandError(f"{ref.element} has no pad {ref.pad!r} any more")
    return pad


def _snapshot(link: _Link) -> ElementSnapshot:
    """The element as plain data: its factory, name and the properties that can be set
    again and differ from a new element's."""
    element = link.element
    fresh = Gst.ElementFactory.make(factory_name(element), None)
    properties: dict[str, Any] = {}
    for ps, codec in exposed_props(element):
        flags = int(ps.flags)
        settable = GObject.ParamFlags.READABLE | GObject.ParamFlags.WRITABLE
        if flags & settable != settable or flags & GObject.ParamFlags.CONSTRUCT_ONLY:
            continue
        value = codec.read(element.get_property(ps.name))
        if fresh is None or value != codec.read(fresh.get_property(ps.name)):
            properties[ps.name] = value
    return ElementSnapshot(
        factory=factory_name(element),
        name=element.get_name(),
        properties=properties,
        sink_pad=link.sink.get_name(),
        src_pad=link.src.get_name() if link.src is not None else None,
    )


def _make(snapshots: list[ElementSnapshot]) -> tuple[Gst.Bin, list[_Link]]:
    """The elements of `snapshots` made again and linked, in a bin of their own."""
    holder = Gst.Bin.new(None)
    chain = []
    for snapshot in snapshots:
        element = Gst.ElementFactory.make(snapshot.factory, snapshot.name)
        if element is None:
            raise CommandError(f"No element {snapshot.factory!r} is installed")
        for name, value in snapshot.properties.items():
            ps = element.find_property(name)
            codec = codec_for(ps) if ps is not None else None
            if codec is None:
                raise CommandError(f"{snapshot.factory} has no property {name!r}")
            try:
                element.set_property(name, codec.write(codec.adapter.validate_python(value)))
            except (ValidationError, TypeError, ValueError) as exc:
                raise CommandError(f"{snapshot.name}.{name} cannot be {value!r}: {exc}") from exc
        holder.add(element)
        src = _pad(element, snapshot.src_pad) if snapshot.src_pad is not None else None
        sink = _pad(element, snapshot.sink_pad or "sink")
        chain.append(_Link(element, sink, src))
    for a, b in pairwise(chain):
        _join(a.src, b.sink)
    return holder, chain


def _parse(fragment: str, *, sink_ended: bool) -> tuple[Gst.Bin, list[_Link]]:
    """The elements of a `gst-launch` fragment, linked, in a bin of their own: a chain of
    elements with one input and one output, or one that ends in a sink."""
    try:
        parsed = Gst.parse_bin_from_description_full(
            fragment, False, None, Gst.ParseFlags.FATAL_ERRORS
        )
    except GLib.Error as exc:
        raise InvalidValueError(f"Invalid element {fragment!r}: {exc.message}") from exc
    what = "ends in a sink" if sink_ended else "has one input and one output"
    bad = InvalidValueError(f"{fragment!r} is not a chain of elements that {what}")
    elements = _retrying(parsed.iterate_elements)
    heads = [e for e in elements if len(p := _sink_pads(e)) == 1 and not p[0].is_linked()]
    if len(heads) != 1:
        raise bad
    chain = [_Link(heads[0], _sink_pads(heads[0])[0], None)]
    while len(srcs := _src_pads(chain[-1].element)) == 1 and (peer := srcs[0].get_peer()):
        following = peer.get_parent_element()
        if following not in elements or len(_sink_pads(following)) != 1:
            raise bad
        chain[-1] = chain[-1]._replace(src=srcs[0])
        chain.append(_Link(following, peer, None))
    last = chain[-1].element
    if len(chain) != len(elements) or any(link.element == last for link in chain[:-1]):
        raise bad
    if sink_ended:
        if not _is_sink(last):
            raise bad
    else:
        if not all(_one_in_one_out(link.element) for link in chain):
            raise bad
        chain[-1] = chain[-1]._replace(src=_src_pads(last)[0])
    return parsed, chain


class _Hold:
    """What `upstream` sends in caps `sink` does not accept, held back until it sends caps that
    `sink` does: linking asked the elements upstream for new ones. Pushed into `sink`, a queue
    or a tee upstream would fail the stream with not-negotiated.

    The sticky events after the caps (the segment) wait too, else `sink` gets them before its
    caps; the pad sends them again after the new caps. The hold ends once `upstream` links to
    another pad."""

    def __init__(
        self,
        player: "Player",
        upstream: Gst.Pad,
        sink: Gst.Pad,
        caps: Gst.Caps,
        future: "asyncio.Future[bool]",
    ):
        self._player = player
        self.upstream = upstream
        self.caps = caps
        self._sink = sink
        self._lock = threading.Lock()
        self._probe: int | None = None
        self._future: asyncio.Future[bool] = future
        data = Gst.PadProbeType.BUFFER | Gst.PadProbeType.BUFFER_LIST
        with self._lock:  # before the first callback reads the probe
            self._probe = upstream.add_probe(data | Gst.PadProbeType.EVENT_DOWNSTREAM, self._held)

    @classmethod
    def of(
        cls, player: "Player", upstream: Gst.Pad, sink: Gst.Pad, future: "asyncio.Future[bool]"
    ) -> "_Hold | None":
        """A hold when `sink` does not accept the caps `upstream` sends now, else None. On
        any thread: `future`, of the loop, tells it the caps came."""
        caps = upstream.get_current_caps()
        if caps is None or sink.query_accept_caps(caps):
            return None
        return cls(player, upstream, sink, caps, future)

    def _held(self, pad: Gst.Pad, info: Gst.PadProbeInfo) -> Gst.PadProbeReturn:
        with self._lock:
            if self._probe is None or pad.get_peer() != self._sink:
                self._probe = None
                return Gst.PadProbeReturn.REMOVE
            if not info.type & Gst.PadProbeType.EVENT_DOWNSTREAM:
                return Gst.PadProbeReturn.DROP  # a buffer in the old caps
            event = info.get_event()
            caps = event.parse_caps() if event.type == Gst.EventType.CAPS else None
            if caps is not None and self._sink.query_accept_caps(caps):
                self._probe = None
                self._player._call_soon(self._resolve)
                return Gst.PadProbeReturn.REMOVE
            sticky = Gst.EventType.get_flags(event.type) & Gst.EventTypeFlags.STICKY
            before = int(event.type) < int(Gst.EventType.CAPS)
            if before or not sticky or event.type == Gst.EventType.EOS:
                return Gst.PadProbeReturn.OK
            return Gst.PadProbeReturn.DROP  # caps it does not take, or what goes with them

    def _resolve(self) -> None:
        if not self._future.done():
            self._future.set_result(True)

    def release(self) -> None:
        """On any thread: let the data go again, as it comes."""
        with self._lock:
            if self._probe is not None:
                self.upstream.remove_probe(self._probe)
                self._probe = None

    async def wait(self, timeout: float) -> bool:
        """Whether upstream switched to caps `sink` accepts within `timeout` seconds."""
        try:
            return await asyncio.wait_for(asyncio.shield(self._future), timeout)
        except TimeoutError:
            return False


class _Handoff:
    """What the probe callbacks of one change hand the loop: the switch, made once, and its
    error, if any. The callbacks run on streaming threads, and the loop gives up on them."""

    def __init__(self, player: "Player") -> None:
        self._player = player
        self.lock = threading.RLock()  # a callback may run inside another, on one thread
        self.done = False  # switched, failed, or given up
        self.started = False  # the EOS went into the elements
        self.abandoned = False  # given up on: the EOS may come out still
        self.probes: dict[str, tuple[Gst.Pad, int]] = {}
        self._future: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()

    def finish(self, error: str | None) -> None:
        """Under `lock`: the switch is made, or failed with `error`; tell the loop."""
        self.done = True
        self._player._call_soon(self._resolve, error)

    def _resolve(self, error: str | None) -> None:
        if not self._future.done():
            self._future.set_result(error)

    def add(self, name: str, pad: Gst.Pad, kind: Gst.PadProbeType, callback: Any) -> None:
        """Under `lock`: add the probe `name`."""
        self.probes[name] = (pad, pad.add_probe(kind, callback))

    def remove(self, name: str) -> None:
        """Under `lock`: remove the probe `name`, if it is there."""
        if (probe := self.probes.pop(name, None)) is not None:
            probe[0].remove_probe(probe[1])

    async def wait(self, timeout: float) -> str | None:
        return await asyncio.wait_for(asyncio.shield(self._future), timeout)


class Editor:
    """The changes to one player's topology, one at a time."""

    def __init__(self, player: "Player") -> None:
        self._player = player
        self._lock = asyncio.Lock()  # never waited for: a second change is refused

    def refusal(self) -> str | None:
        """Why no change can be made now, else None."""
        if self._lock.locked():
            return BUSY
        player = self._player
        if (
            player._machine.stuck_reason() is not None
            or player.pending != Gst.State.VOID_PENDING
            or player.state == Gst.State.PAUSED
        ):
            return PAUSED
        return None

    @contextlib.asynccontextmanager
    async def _editing(self) -> AsyncIterator[None]:
        if (refusal := self.refusal()) is not None:
            raise CommandError(refusal)
        async with self._lock:
            yield

    # -- the commands -- #

    async def insert(self, element: str, after: str) -> list[str]:
        async with self._editing():
            keys = self._player.element_keys()
            upstream = self._linked_src(after, keys)
            bin = upstream.get_parent_element().get_parent()
            downstream = upstream.get_peer()
            holder, chain = _parse(element, sink_ended=False)
            self._check_new(bin, chain, [])
            _check_links(upstream, chain, downstream)
            change = InsertChangeSpec(
                label=f"insert {_text(chain)} after {after}",
                origin=origin.get(),
                bin=self._key(bin, keys),
                upstream=_ref(upstream),
                downstream=_ref(downstream),
                elements=[_snapshot(link) for link in chain],
            )
            await self._splice(bin, upstream, [], holder, chain, downstream)
            self._player._history.add(change)
            return self._keys_of(chain)

    async def remove(self, element: str) -> None:
        async with self._editing():
            keys = self._player.element_keys()
            link, upstream, downstream = self._placed(element, keys)
            bin = link.element.get_parent()
            _check_links(upstream, [], downstream)
            change = RemoveChangeSpec(
                label=f"remove {element}",
                origin=origin.get(),
                bin=self._key(bin, keys),
                upstream=_ref(upstream),
                downstream=_ref(downstream),
                elements=[_snapshot(link)],
            )
            await self._splice(bin, upstream, [link], None, [], downstream)
            self._player._history.add(change)

    async def replace(self, element: str, by: str) -> list[str]:
        async with self._editing():
            keys = self._player.element_keys()
            link, upstream, downstream = self._placed(element, keys)
            bin = link.element.get_parent()
            holder, chain = _parse(by, sink_ended=False)
            self._check_new(bin, chain, [link])
            _check_links(upstream, chain, downstream)
            change = ReplaceChangeSpec(
                label=f"replace {element} by {_text(chain)}",
                origin=origin.get(),
                bin=self._key(bin, keys),
                upstream=_ref(upstream),
                downstream=_ref(downstream),
                elements=[_snapshot(link)],
                by=[_snapshot(link) for link in chain],
            )
            await self._splice(bin, upstream, [link], holder, chain, downstream)
            self._player._history.add(change)
            return self._keys_of(chain)

    async def branch(self, tee: str, element: str) -> list[str]:
        async with self._editing():
            keys = self._player.element_keys()
            found = self._element(tee, keys)
            template = _request_template(found)
            if template is None:
                raise CommandError(f"{tee} has no pads to request: it is not a tee")
            bin = found.get_parent()
            holder, chain = _parse(element, sink_ended=True)
            self._check_new(bin, chain, [])
            _check_tee(found, chain)
            pad = await self._attach(found, template.name_template, holder, chain)
            self._player._history.add(
                BranchChangeSpec(
                    label=f"branch {tee}: {_text(chain)}",
                    origin=origin.get(),
                    bin=self._key(bin, keys),
                    tee=_ref(pad),
                    template=template.name_template,
                    elements=[_snapshot(link) for link in chain],
                )
            )
            return self._keys_of(chain)

    async def prune(self, element: str) -> None:
        async with self._editing():
            keys = self._player.element_keys()
            head, pad, chain = self._branch_of(element, keys)
            change = PruneChangeSpec(
                label=f"prune {element}",
                origin=origin.get(),
                bin=self._key(head.get_parent(), keys),
                tee=_ref(pad),
                template=pad.get_pad_template().name_template,
                elements=[_snapshot(link) for link in chain],
            )
            await self._detach(pad, chain)
            self._player._history.add(change)

    # -- undo and redo -- #

    async def apply(self, change: EditChangeSpec, *, undo: bool) -> None:
        """Apply `change` again, or its inverse, from its plain data and without recording
        it: the elements are made again under their names."""
        async with self._editing():
            keys = self._player.element_keys()
            bin = self._player.pipeline if change.bin is None else keys.get(change.bin)
            if not isinstance(bin, Gst.Bin):
                raise CommandError(f"No bin {change.bin!r} any more")
            match change:
                case InsertChangeSpec() | RemoveChangeSpec() | ReplaceChangeSpec():
                    put, taken = [], change.elements
                    if isinstance(change, ReplaceChangeSpec):
                        put = change.by
                    if isinstance(change, InsertChangeSpec):
                        put, taken = taken, put
                    if undo:
                        put, taken = taken, put
                    upstream = _find(bin, change.upstream)
                    downstream = _find(bin, change.downstream)
                    old = self._existing(bin, upstream, taken, downstream)
                    holder, chain = _make(put)
                    self._check_new(bin, chain, old)
                    _check_links(upstream, chain, downstream)
                    await self._splice(bin, upstream, old, holder, chain, downstream)
                case BranchChangeSpec() | PruneChangeSpec():
                    if undo == isinstance(change, BranchChangeSpec):  # take the branch away
                        head = _child(bin, change.elements[0].name)
                        sink = head.get_static_pad(change.elements[0].sink_pad or "sink")
                        pad = sink.get_peer() if sink is not None else None
                        if pad is None:
                            raise CommandError(f"{head.get_name()} is not on the tee any more")
                        old = self._existing(bin, pad, change.elements, None)
                        await self._detach(pad, old)
                    else:
                        tee = _child(bin, change.tee.element or "")
                        holder, chain = _make(change.elements)
                        self._check_new(bin, chain, [])
                        _check_tee(tee, chain)
                        await self._attach(tee, change.template, holder, chain, change.tee.pad)

    def edits(self, key: str, keys: dict[str, Gst.Element]) -> list[str]:
        """The commands that can change the topology at the element of `key`, as far as its
        pads and links go: `insert` after it, `remove` or `replace` it, `branch` it (a tee),
        `prune` it (on a pad of a tee). Whether a change can be made now is `refusal()`'s.
        A bin has none, though the commands take some: an insert after its ghost pad."""
        element = keys[key]
        if isinstance(element, Gst.Bin) or not in_plain_bins(element):
            return []
        edits = []
        if any(pad.is_linked() for pad in _src_pads(element)):
            edits.append("insert")
        with contextlib.suppress(CommandError):
            self._placed(key, keys)
            # not whether its neighbours link without it: caps queries up the whole stream
            edits += ["remove", "replace"]
        if _request_template(element) is not None:
            edits.append("branch")
        with contextlib.suppress(CommandError):
            self._branch_of(key, keys)
            edits.append("prune")
        return edits

    # -- checks -- #

    def _element(self, key: str, keys: dict[str, Gst.Element]) -> Gst.Element:
        """The element of `key`, at the top or in plain bins."""
        element = keys.get(key)
        if element is None:
            raise UnknownNameError(f"Unknown element {key!r}", hint=hints.did_you_mean(key, keys))
        if element == self._player.pipeline or not in_plain_bins(element):
            raise CommandError(f"{key} is not one of the elements of the description")
        return element

    def _linked_src(self, after: str, keys: dict[str, Gst.Element]) -> Gst.Pad:
        """The src pad of `key` or `key:pad`, linked now."""
        key, colon, name = after.rpartition(":")
        if not colon:
            key, name = after, ""
        element = self._element(key, keys)
        if name:
            pad = element.get_static_pad(name)
            if pad is None or pad.get_direction() != Gst.PadDirection.SRC:
                pads = [p.get_name() for p in _src_pads(element)]
                hint = hints.did_you_mean(name, pads, prefix=f"{key}:")
                raise UnknownNameError(f"{key} has no src pad {name!r}", hint=hint)
        else:
            srcs = _src_pads(element)
            if not srcs:
                raise CommandError(f"{key} has no src pad")
            if len(srcs) > 1:
                names = " or ".join(f"{key}:{p.get_name()}" for p in srcs)
                raise CommandError(f"{key} has several src pads: name one, as {names}")
            pad = srcs[0]
        if not pad.is_linked():
            raise CommandError(f"{after} is not linked")
        return pad

    def _placed(self, key: str, keys: dict[str, Gst.Element]) -> tuple[_Link, Gst.Pad, Gst.Pad]:
        """The element of `key` with one input and one output, linked on both, and its peers."""
        element = self._element(key, keys)
        if not _one_in_one_out(element):
            raise CommandError(f"{key} does not have one input and one output")
        (sink,), (src,) = _sink_pads(element), _src_pads(element)
        upstream, downstream = sink.get_peer(), src.get_peer()
        if upstream is None or downstream is None:
            raise CommandError(f"{key} is not linked on both sides")
        link = _Link(element, sink, src)
        self._check_old([link], keys)
        return link, upstream, downstream

    def _branch_of(
        self, key: str, keys: dict[str, Gst.Element]
    ) -> tuple[Gst.Element, Gst.Pad, list[_Link]]:
        """The element of `key` on a request pad of a tee, that pad, and the chain from the
        element down to its sink, none of which an alias targets."""
        head = self._element(key, keys)
        sinks = _sink_pads(head)
        pad = sinks[0].get_peer() if len(sinks) == 1 else None
        tee = pad.get_parent() if pad is not None else None
        if (
            pad is None
            or not isinstance(tee, Gst.Element)
            or _request_template(tee) is None
            or pad.get_pad_template() is None
            or pad.get_pad_template().presence != Gst.PadPresence.REQUEST
        ):
            raise CommandError(f"{key} is not on a pad of a tee")
        chain = self._downstream(head, sinks[0], key)
        self._check_old(chain, keys)
        return head, pad, chain

    def _downstream(self, head: Gst.Element, sink: Gst.Pad, key: str) -> list[_Link]:
        """The chain from `head` down to a sink, each element fed by the one before only."""
        chain: list[_Link] = []
        element = head
        while element not in [link.element for link in chain]:  # a loop leads nowhere
            srcs = _src_pads(element)
            if not srcs and _is_sink(element):
                chain.append(_Link(element, sink, None))
                return chain
            peer = srcs[0].get_peer() if len(srcs) == 1 else None
            following = peer.get_parent_element() if peer is not None else None
            if peer is None or following is None or len(_sink_pads(following)) != 1:
                raise CommandError(f"{key} does not lead to a sink in a chain of elements")
            chain.append(_Link(element, sink, srcs[0]))
            element, sink = following, peer
        raise CommandError(f"{key} does not lead to a sink in a chain of elements")

    def _check_old(self, chain: list[_Link], keys: dict[str, Gst.Element]) -> None:
        """Refuse to take out an element an alias of the player's class targets."""
        targets = {
            keys.get(alias.target.rpartition(".")[0]): name
            for name, alias in self._player._declarations().props.items()
        }
        for link in chain:
            if (name := targets.get(link.element)) is not None:
                raise CommandError(
                    f"{link.element.get_name()} is the target of the property {name!r}"
                )

    def _check_new(self, bin: Gst.Bin, chain: list[_Link], taken: list[_Link]) -> None:
        """Refuse a chain with a name the bin has, but for the elements `taken` out for it."""
        names = {e.get_name() for e in _retrying(bin.iterate_elements)}
        names -= {link.element.get_name() for link in taken}
        for link in chain:
            if link.element.get_name() in names:
                where = "The pipeline" if bin == self._player.pipeline else bin.get_name()
                raise CommandError(
                    f"{where} has an element named {link.element.get_name()!r} already"
                )

    def _existing(
        self,
        bin: Gst.Bin,
        upstream: Gst.Pad,
        snapshots: list[ElementSnapshot],
        downstream: Gst.Pad | None,
    ) -> list[_Link]:
        """The elements of `snapshots` where a change put them: from `upstream` on, and on to
        `downstream`, or down to a sink when it is None."""
        chain = []
        at = upstream
        for snapshot in snapshots:
            element = _child(bin, snapshot.name)
            sink = element.get_static_pad(snapshot.sink_pad or "sink")
            if factory_name(element) != snapshot.factory or sink is None or at.get_peer() != sink:
                raise CommandError(f"{snapshot.name} is not where the change put it any more")
            src = element.get_static_pad(snapshot.src_pad) if snapshot.src_pad else None
            chain.append(_Link(element, sink, src))
            if src is not None:
                at = src
        if downstream is not None and at.get_peer() != downstream:
            raise CommandError("The elements are not linked as the change left them any more")
        return chain

    # -- the changes -- #

    def _direct(self) -> bool:
        """Whether no data flows, so pads can be linked at once."""
        player = self._player
        return (
            player.state in (Gst.State.NULL, Gst.State.READY)
            or player.ended
            or player.error is not None
        )

    async def _splice(
        self,
        bin: Gst.Bin,
        upstream: Gst.Pad,
        old: list[_Link],
        holder: Gst.Bin | None,
        new: list[_Link],
        downstream: Gst.Pad,
    ) -> None:
        """Put `new`, in `holder`, between `upstream` and `downstream` instead of `old`, either
        empty. While data flows in caps `new` does not accept, wait for upstream to switch to
        caps it does, and put `old` back when it does not."""
        live = not self._direct()
        holds: list[_Hold] = []
        relink = self._relinker(bin, upstream, old, holder, new, downstream, holds, live)
        try:
            if not live:
                error = relink()
            elif not old:
                error = await self._when_idle(upstream, relink)
            else:
                error = await self._drained(upstream, old, relink)
        except BaseException:
            _drop(new)
            raise
        if error is not None:
            _drop(new)
            if live and old:
                names = ", ".join(link.element.get_name() for link in old)
                error += f": {names} drained and may no longer pass data"
            raise CommandError(error)
        timeout = self._player.edit_timeout
        if holds and not await holds[0].wait(timeout):
            await self._unsplice(bin, holds[0], old, new, downstream)
            raise CommandError(
                f"{_text(new) or _owner(downstream)} does not accept "
                f"{holds[0].caps.to_string()} and {_owner(upstream)} did not switch "
                f"within {timeout:g} s"
            )
        target = new[0].sink if new else downstream
        self._player._watch.repeer(old[0].sink if old else downstream, target)
        _drop(old)

    def _relinker(
        self,
        bin: Gst.Bin,
        upstream: Gst.Pad,
        old: list[_Link],
        holder: Gst.Bin | None,
        new: list[_Link],
        downstream: Gst.Pad,
        holds: list[_Hold],
        live: bool,
    ) -> Callable[[], str | None]:
        """What puts `new`, in `holder` or in no bin, in place of `old` in `bin`, on any thread,
        or puts the elements and links back as they were and says why not. `old` leaves the
        bin first, so `new` may take its names. While `live`, it holds back caps `new` does not
        accept, the hold in `holds`."""
        entry = old[0].sink if old else downstream
        exit = old[-1].src if old else None
        target = new[0].sink if new else downstream
        accepted: asyncio.Future[bool] = asyncio.get_running_loop().create_future()

        def relink() -> str | None:
            try:
                upstream.unlink(entry)
                if exit is not None:
                    exit.unlink(downstream)
                for link in old:
                    bin.remove(link.element)
                _adopt(holder, new, bin)
                _join(upstream, target)
                if new:
                    _join(new[-1].src, downstream)
                if live and (hold := _Hold.of(self._player, upstream, target, accepted)):
                    holds.append(hold)
                for link in reversed(new):
                    link.element.sync_state_with_parent()
                return None
            except Exception as exc:  # here, in a probe: an unlinked stream would stop
                why = str(exc) if isinstance(exc, CommandError) else f"{_text(new)}: {exc}"
                try:
                    for hold in holds:
                        hold.release()
                    restore()
                except Exception as also:
                    return f"{why}, and the links could not be put back: {also}"
                return why

        def restore() -> None:
            for pad in (upstream, exit, new[-1].src if new else None):
                if pad is not None and (peer := pad.get_peer()) is not None:
                    pad.unlink(peer)
            for link in new:
                if link.element.get_parent() == bin:
                    bin.remove(link.element)
            _adopt(None, old, bin)
            _join(upstream, entry)
            if exit is not None:
                _join(exit, downstream)

        return relink

    async def _unsplice(
        self, bin: Gst.Bin, hold: _Hold, old: list[_Link], new: list[_Link], downstream: Gst.Pad
    ) -> None:
        """Take `new` out again, as upstream did not switch to caps it accepts, and put `old`
        back, which took the caps upstream sends: `old` is out of the bin, stopped here to
        forget the EOS of its drain."""
        _drop(old)
        relink = self._relinker(bin, hold.upstream, new, None, old, downstream, [], False)

        def back() -> str | None:
            hold.release()
            return relink()

        try:
            error = await self._when_idle(hold.upstream, back)
        except CommandError:
            hold.release()
            raise
        if error is not None:
            raise CommandError(error)
        _drop(new)

    async def _attach(
        self,
        tee: Gst.Element,
        template: str,
        holder: Gst.Bin,
        new: list[_Link],
        name: str | None = None,
    ) -> Gst.Pad:
        """Move `new` from `holder` into the bin of `tee`, start it and link it to a new pad of
        `tee`, named `name` when it is free."""
        pad = None
        try:
            _adopt(holder, new, tee.get_parent())
            for link in reversed(new):
                link.element.sync_state_with_parent()
            if name is not None and tee.get_static_pad(name) is None:
                pad = tee.request_pad(tee.get_pad_template(template), name, None)
            pad = pad or tee.request_pad_simple(template)
            if pad is None:
                raise CommandError(f"{tee.get_name()} gave no pad for {_text(new)}")
            _join(pad, new[0].sink)
        except BaseException:
            if pad is not None:
                tee.release_request_pad(pad)
            _drop(new)
            raise
        return pad

    async def _detach(self, pad: Gst.Pad, old: list[_Link]) -> None:
        """Take `old` off the request pad `pad` of a tee, and release it."""
        tee = pad.get_parent_element()

        def unlink() -> None:
            pad.unlink(old[0].sink)

        if self._direct():
            unlink()
        else:
            await self._drained(pad, old, unlink)
        tee.release_request_pad(pad)
        _drop(old)

    async def _when_idle(self, pad: Gst.Pad, relink: Callable[[], str | None]) -> str | None:
        """Call `relink` in an IDLE probe of `pad`: no data goes through it meanwhile."""
        handoff = _Handoff(self._player)

        def idle(pad: Gst.Pad, info: Gst.PadProbeInfo) -> Gst.PadProbeReturn:
            with handoff.lock:
                if not handoff.done:
                    handoff.finish(relink())
            return Gst.PadProbeReturn.REMOVE

        with handoff.lock:  # it may be called at once, here
            probe = pad.add_probe(Gst.PadProbeType.IDLE, idle)
        timeout = self._player.edit_timeout
        try:
            return await handoff.wait(timeout)
        except TimeoutError:
            with handoff.lock:
                if not handoff.done:
                    handoff.done = True
                    pad.remove_probe(probe)
                    raise CommandError(f"No pause in the data within {timeout:g} s") from None
            return await handoff.wait(timeout)  # it switched meanwhile

    async def _drained(
        self, upstream: Gst.Pad, old: list[_Link], relink: Callable[[], str | None]
    ) -> str | None:
        """Block `upstream`, send an EOS into `old` and call `relink` once it reaches their
        end, then let the data go on. The EOS is dropped at the last src pad; a chain that
        ends in a sink lets it in, so a muxer finishes its file."""
        handoff = _Handoff(self._player)
        last = old[-1].src
        watched = last if last is not None else old[-1].sink  # where the EOS comes out

        def switch() -> None:
            """Under the lock: relink, once, and let the data flow."""
            if not handoff.done:
                handoff.finish(relink())
                handoff.remove("block")

        def eos(pad: Gst.Pad, info: Gst.PadProbeInfo) -> Gst.PadProbeReturn:
            kind = info.get_event().type
            with handoff.lock:
                if handoff.abandoned:  # the EOS sent goes no further, and then the probe
                    if kind in (Gst.EventType.EOS, Gst.EventType.FLUSH_STOP):
                        handoff.remove("eos")
                    return Gst.PadProbeReturn.DROP if kind == Gst.EventType.EOS else ok
                if kind != Gst.EventType.EOS:
                    return ok
                switch()
            return Gst.PadProbeReturn.DROP if last is not None else ok

        def blocked(pad: Gst.Pad, info: Gst.PadProbeInfo) -> Gst.PadProbeReturn:
            with handoff.lock:
                if handoff.done:
                    return Gst.PadProbeReturn.PASS
                if handoff.started:
                    return ok
                handoff.started = True
                handoff.add("eos", watched, Gst.PadProbeType.EVENT_DOWNSTREAM, eos)
            old[0].sink.send_event(Gst.Event.new_eos())
            return ok

        def idle(pad: Gst.Pad, info: Gst.PadProbeInfo) -> Gst.PadProbeReturn:
            with handoff.lock:
                switch()
            return Gst.PadProbeReturn.REMOVE

        ok = Gst.PadProbeReturn.OK
        with handoff.lock:  # before the first callback reads the probe
            handoff.add("block", upstream, Gst.PadProbeType.BLOCK_DOWNSTREAM, blocked)
        timeout = self._player.edit_timeout
        try:
            return await handoff.wait(timeout)
        except TimeoutError:
            return await self._forced(handoff, old, switch, idle)

    async def _forced(
        self,
        handoff: _Handoff,
        old: list[_Link],
        switch: Callable[[], None],
        idle: Callable[[Gst.Pad, Gst.PadProbeInfo], Gst.PadProbeReturn],
    ) -> str | None:
        """Switch without the drain, upstream still blocked: once the last src pad of `old`
        pauses, as unlinking a queue's src pad while it pushes stops its stream."""
        timeout = self._player.edit_timeout
        last = old[-1].src
        names = ", ".join(link.element.get_name() for link in old)
        logger.warning("%s did not drain within %g s: switching anyway", names, timeout)
        with handoff.lock:
            if last is None:  # all of it goes: no pad of it is left linked to push into
                switch()
            elif not handoff.done:  # never unlink a pad that may be pushing
                handoff.add("idle", last, Gst.PadProbeType.IDLE, idle)
        try:
            return await handoff.wait(timeout)
        except TimeoutError:
            with handoff.lock:
                if not handoff.done:
                    handoff.done = handoff.abandoned = True
                    handoff.remove("idle")
                    handoff.remove("block")
                    raise CommandError(
                        f"{names} did not drain or pause within {timeout:g} s: they were sent "
                        "an EOS and may no longer pass data"
                    ) from None
            return await handoff.wait(timeout)

    # -- results -- #

    def _key(self, bin: Gst.Bin, keys: dict[str, Gst.Element]) -> str | None:
        if bin == self._player.pipeline:
            return None
        return next(key for key, e in keys.items() if e == bin)

    def _keys_of(self, chain: list[_Link]) -> list[str]:
        keys = {e: key for key, e in self._player.element_keys().items()}
        return [keys[link.element] for link in chain]
