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

_OK = Gst.PadLinkReturn.OK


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
        if a.src is None or a.src.link(b.sink) != _OK:
            raise CommandError(f"{a.element.get_name()} does not link to {b.element.get_name()}")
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


def _renegotiating(upstream: Gst.Pad, sink: Gst.Pad) -> None:
    """Hold back what `upstream` sends in caps `sink` does not accept, until it sends caps that
    `sink` does: linking asked the elements upstream for new ones. Pushed into `sink`, a queue
    or a tee upstream would fail the stream with not-negotiated.

    The sticky events after the caps (the segment) wait too, else `sink` gets them before its
    caps; the pad sends them again after the new caps."""
    caps = upstream.get_current_caps()
    if caps is None or sink.query_accept_caps(caps):
        return
    caps_type = int(Gst.EventType.CAPS)

    def held(pad: Gst.Pad, info: Gst.PadProbeInfo) -> Gst.PadProbeReturn:
        if not info.type & Gst.PadProbeType.EVENT_DOWNSTREAM:
            return Gst.PadProbeReturn.DROP  # a buffer in the old caps
        event = info.get_event()
        if event.type == Gst.EventType.CAPS and sink.query_accept_caps(event.parse_caps()):
            return Gst.PadProbeReturn.REMOVE
        sticky = Gst.EventType.get_flags(event.type) & Gst.EventTypeFlags.STICKY
        if int(event.type) < caps_type or not sticky or event.type == Gst.EventType.EOS:
            return Gst.PadProbeReturn.OK
        return Gst.PadProbeReturn.DROP  # caps it does not take, or what goes with them

    data = Gst.PadProbeType.BUFFER | Gst.PadProbeType.BUFFER_LIST
    upstream.add_probe(data | Gst.PadProbeType.EVENT_DOWNSTREAM, held)


class _Handoff:
    """What the probe callbacks of one change hand the loop: the switch, made once, and its
    error, if any. The callbacks run on streaming threads, and the loop gives up on them."""

    def __init__(self, player: "Player") -> None:
        self._player = player
        self.lock = threading.RLock()  # a callback may run inside another, on one thread
        self.done = False  # switched, failed, or given up
        self.started = False  # the EOS went into the elements
        self.probes: dict[str, int] = {}
        self._future: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()

    def finish(self, error: str | None) -> None:
        """Under `lock`: the switch is made, or failed with `error`; tell the loop."""
        self.done = True
        self._player._call_soon(self._resolve, error)

    def _resolve(self, error: str | None) -> None:
        if not self._future.done():
            self._future.set_result(error)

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
            self._check_new(bin, chain, upstream)
            change = InsertChangeSpec(
                label=f"insert {_text(chain)} after {after}",
                origin=origin.get(),
                bin=self._key(bin, keys),
                upstream=_ref(upstream),
                downstream=_ref(downstream),
                elements=[_snapshot(link) for link in chain],
            )
            await self._splice(bin, upstream, [], self._adopt(holder, chain, bin), downstream)
            self._player._history.add(change)
            return self._keys_of(chain)

    async def remove(self, element: str) -> None:
        async with self._editing():
            keys = self._player.element_keys()
            link, upstream, downstream = self._placed(element, keys)
            bin = link.element.get_parent()
            change = RemoveChangeSpec(
                label=f"remove {element}",
                origin=origin.get(),
                bin=self._key(bin, keys),
                upstream=_ref(upstream),
                downstream=_ref(downstream),
                elements=[_snapshot(link)],
            )
            await self._splice(bin, upstream, [link], [], downstream)
            self._player._history.add(change)

    async def replace(self, element: str, by: str) -> list[str]:
        async with self._editing():
            keys = self._player.element_keys()
            link, upstream, downstream = self._placed(element, keys)
            bin = link.element.get_parent()
            holder, chain = _parse(by, sink_ended=False)
            self._check_new(bin, chain, upstream)
            change = ReplaceChangeSpec(
                label=f"replace {element} by {_text(chain)}",
                origin=origin.get(),
                bin=self._key(bin, keys),
                upstream=_ref(upstream),
                downstream=_ref(downstream),
                elements=[_snapshot(link)],
                by=[_snapshot(link) for link in chain],
            )
            new = self._adopt(holder, chain, bin)
            await self._splice(bin, upstream, [link], new, downstream)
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
            self._check_new(bin, chain, None)
            pad = await self._attach(found, template.name_template, self._adopt(holder, chain, bin))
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
            head = self._element(element, keys)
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
                raise CommandError(f"{element} is not on a pad of a tee")
            chain = self._downstream(head, sinks[0], element)
            self._check_old(chain, keys)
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
                    self._check_new(bin, chain, upstream)
                    new = self._adopt(holder, chain, bin)
                    await self._splice(bin, upstream, old, new, downstream)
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
                        self._check_new(bin, chain, None)
                        new = self._adopt(holder, chain, bin)
                        await self._attach(tee, change.template, new, name=change.tee.pad)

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

    def _downstream(self, head: Gst.Element, sink: Gst.Pad, key: str) -> list[_Link]:
        """The chain from `head` down to a sink, each element fed by the one before only."""
        chain = []
        element = head
        while True:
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

    def _check_new(self, bin: Gst.Bin, chain: list[_Link], upstream: Gst.Pad | None) -> None:
        """Refuse a chain with a name the bin has, or that does not take the caps flowing
        and cannot take any upstream could switch to: linking it asks upstream for new caps."""
        names = {e.get_name() for e in _retrying(bin.iterate_elements)}
        for link in chain:
            if link.element.get_name() in names:
                where = "The pipeline" if bin == self._player.pipeline else bin.get_name()
                raise CommandError(
                    f"{where} has an element named {link.element.get_name()!r} already"
                )
        if not chain or upstream is None or (caps := upstream.get_current_caps()) is None:
            return
        sink = chain[0].sink
        if not sink.query_accept_caps(caps):
            if not upstream.query_caps(None).can_intersect(sink.query_caps(None)):
                raise CommandError(f"{_text(chain)} does not accept {caps.to_string()}")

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
            if sink is None or at.get_peer() != sink:
                raise CommandError(f"{snapshot.name} is not where the change put it any more")
            src = element.get_static_pad(snapshot.src_pad) if snapshot.src_pad else None
            chain.append(_Link(element, sink, src))
            if src is not None:
                at = src
        if downstream is not None and at.get_peer() != downstream:
            raise CommandError("The elements are not linked as the change left them any more")
        return chain

    # -- the changes -- #

    def _adopt(self, holder: Gst.Bin, chain: list[_Link], bin: Gst.Bin) -> list[_Link]:
        """Move the chain from its holder into `bin`, linked as it was."""
        pairs = [(a.src, b.sink) for a, b in pairwise(chain)]
        for link in chain:
            holder.remove(link.element)
        for link in chain:
            bin.add(link.element)
        for src, sink in pairs:
            if src is None or src.link(sink) != _OK:
                self._drop(bin, chain)
                raise CommandError(f"{_text(chain)} does not link in {bin.get_name()}")
        return chain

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
        new: list[_Link],
        downstream: Gst.Pad,
    ) -> None:
        """Put `new` between `upstream` and `downstream` instead of `old`, either empty."""
        entry = old[0].sink if old else downstream
        exit = old[-1].src if old else None

        def relink() -> str | None:
            """Link the pads, or restore the links and say why not: on any thread."""
            upstream.unlink(entry)
            if exit is not None:
                exit.unlink(downstream)
            target = new[0].sink if new else downstream
            ret = upstream.link(target)
            if ret == _OK and new:
                last = new[-1].src
                assert last is not None
                if (ret := last.link(downstream)) != _OK:
                    upstream.unlink(target)
            if ret == _OK:
                if new:
                    _renegotiating(upstream, new[0].sink)
                for link in reversed(new):
                    link.element.sync_state_with_parent()
                return None
            upstream.link(entry)
            if exit is not None:
                exit.link(downstream)
            return f"{_text(new) or 'the pads'} did not link: {ret.value_nick}"

        try:
            if self._direct():
                error = relink()
            elif not old:
                error = await self._when_idle(upstream, relink)
            else:
                error = await self._drained(upstream, old, relink)
        except BaseException:
            self._drop(bin, new)
            raise
        if error is not None:
            self._drop(bin, new)
            raise CommandError(error)
        self._player._watch.repeer(entry, new[0].sink if new else downstream)
        self._drop(bin, old)

    async def _attach(
        self, tee: Gst.Element, template: str, new: list[_Link], *, name: str | None = None
    ) -> Gst.Pad:
        """Start `new` and link it to a new pad of `tee`, named `name` when it is free."""
        bin = tee.get_parent()
        for link in reversed(new):
            link.element.sync_state_with_parent()
        pad = None
        if name is not None and tee.get_static_pad(name) is None:
            pad = tee.request_pad(tee.get_pad_template(template), name, None)
        pad = pad or tee.request_pad_simple(template)
        if pad is None or (ret := pad.link(new[0].sink)) != _OK:
            if pad is not None:
                tee.release_request_pad(pad)
            self._drop(bin, new)
            why = "no pad" if pad is None else ret.value_nick
            raise CommandError(f"{_text(new)} did not link to {tee.get_name()}: {why}")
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
        self._drop(tee.get_parent(), old)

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
                upstream.remove_probe(handoff.probes["block"])

        def eos(pad: Gst.Pad, info: Gst.PadProbeInfo) -> Gst.PadProbeReturn:
            if info.get_event().type != Gst.EventType.EOS:
                return Gst.PadProbeReturn.OK
            with handoff.lock:
                switch()
            return Gst.PadProbeReturn.DROP if last is not None else Gst.PadProbeReturn.OK

        def blocked(pad: Gst.Pad, info: Gst.PadProbeInfo) -> Gst.PadProbeReturn:
            with handoff.lock:
                if handoff.done:
                    return Gst.PadProbeReturn.PASS
                if handoff.started:
                    return Gst.PadProbeReturn.OK
                handoff.started = True
                handoff.probes["eos"] = watched.add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, eos)
            old[0].sink.send_event(Gst.Event.new_eos())
            return Gst.PadProbeReturn.OK

        def idle(pad: Gst.Pad, info: Gst.PadProbeInfo) -> Gst.PadProbeReturn:
            with handoff.lock:
                switch()
            return Gst.PadProbeReturn.REMOVE

        with handoff.lock:  # before the first callback reads the probe
            handoff.probes["block"] = upstream.add_probe(Gst.PadProbeType.BLOCK_DOWNSTREAM, blocked)
        timeout = self._player.edit_timeout
        try:
            return await handoff.wait(timeout)
        except TimeoutError:
            return await self._forced(handoff, upstream, old, switch, idle)

    async def _forced(
        self,
        handoff: _Handoff,
        upstream: Gst.Pad,
        old: list[_Link],
        switch: Callable[[], None],
        idle: Callable[[Gst.Pad, Gst.PadProbeInfo], Gst.PadProbeReturn],
    ) -> str | None:
        """Switch without the drain, `upstream` still blocked: once the last src pad of `old`
        pauses, as unlinking a queue's src pad while it pushes stops its stream."""
        timeout = self._player.edit_timeout
        last = old[-1].src
        names = ", ".join(link.element.get_name() for link in old)
        logger.warning("%s did not drain within %g s: switching anyway", names, timeout)
        with handoff.lock:
            if last is None:  # all of it goes: no pad of it is left linked to push into
                switch()
            elif not handoff.done:  # never unlink a pad that may be pushing
                handoff.probes["idle"] = last.add_probe(Gst.PadProbeType.IDLE, idle)
        try:
            return await handoff.wait(timeout)
        except TimeoutError:
            with handoff.lock:
                if not handoff.done:
                    handoff.done = True
                    assert last is not None  # else it switched
                    last.remove_probe(handoff.probes["idle"])
                    upstream.remove_probe(handoff.probes["block"])
                    raise CommandError(
                        f"{names} did not drain or pause within {timeout:g} s"
                    ) from None
            return await handoff.wait(timeout)

    def _drop(self, bin: Gst.Bin, chain: list[_Link]) -> None:
        """Stop the elements of `chain` and take them out of `bin`."""
        for link in chain:
            link.element.set_state(Gst.State.NULL)
            bin.remove(link.element)

    # -- results -- #

    def _key(self, bin: Gst.Bin, keys: dict[str, Gst.Element]) -> str | None:
        if bin == self._player.pipeline:
            return None
        return next(key for key, e in keys.items() if e == bin)

    def _keys_of(self, chain: list[_Link]) -> list[str]:
        keys = {e: key for key, e in self._player.element_keys().items()}
        return [keys[link.element] for link in chain]
