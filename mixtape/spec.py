"""The wire spec of a player: what `describe()`, `mixtape inspect --json` and `GET /api/model` say.

Plain pydantic models that serialise to JSON with JSON Schema value types, free of GObject
introspection so that clients and tools can import them without GStreamer. `mixtape.model`
builds them from the pipeline's elements and the declarations on `Player` subclasses.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class _Spec(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, serialize_by_alias=True)


class PropSpec(_Spec):
    """A readable and/or writable value: an element property, an alias, a computed property
    or a built-in."""

    path: str
    """`enc.bitrate` for element properties (`a.enc.bitrate` when the name is not unique),
    a bare name for aliases, computed properties and built-ins, `feature.name` for those of
    a feature"""
    builtin: bool = False
    """One of the properties every player has: `state`, `position` and `duration`"""
    element: str | None = None
    property: str | None = None
    """The element and its GObject property name, for element properties and aliases"""
    target: str | None = None
    """The element path an alias stands for"""
    value_schema: dict[str, Any] = Field(alias="schema")
    """JSON Schema of the value, serialised as `schema`"""
    readable: bool = True
    writable: bool = True
    controllable: bool = False
    mutable: Literal["playing", "paused", "ready"] | None = None
    """The least restrictive state the element declares for changes. A hint only."""
    description: str | None = None


class CommandSpec(_Spec):
    name: str
    description: str | None = None
    parameters: dict[str, Any]
    """JSON Schema object of the arguments"""
    result: dict[str, Any] | None = None
    builtin: bool = False


class ElementSpec(_Spec):
    name: str
    factory: str
    description: str | None = None
    properties: dict[str, PropSpec]
    """Keyed by GObject property name"""


class PlayerSpec(_Spec):
    name: str
    features: list[str] = Field(default_factory=list)
    """The names of the features the player has enabled, as `mixtape inspect` lists them"""
    commands: dict[str, CommandSpec]
    properties: dict[str, PropSpec]
    """The built-ins, the declared aliases and the computed properties"""
    elements: dict[str, ElementSpec]
    unavailable: dict[str, str] = Field(default_factory=dict)
    """The commands that cannot run now, with the reason; a snapshot as of `describe()`"""


class NodeSpec(_Spec):
    name: str
    factory: str
    parent: str | None = None
    """The key of the bin it is in, None for the pipeline's own children"""
    bin: bool = False
    exposed: bool = False
    """Whether the model has it among its elements"""
    edits: list[str] = Field(default_factory=list)
    """The commands that change the topology that its pads and links allow on it:
    `insert` after it, `remove` and `replace` it, `branch` it, `prune` it. While the pipeline
    is paused they are refused all the same, as `unavailable` says"""


class LinkSpec(_Spec):
    """Data flowing between two elements that are not bins, through any bins' ghost pads."""

    source: str
    source_pad: str
    sink: str
    sink_pad: str
    caps: str | None = None
    """The negotiated caps, once there are some"""


class GraphSpec(_Spec):
    """A snapshot of the pipeline's topology, which changes as elements add pads."""

    pipeline: str
    """The pipeline's key: it holds the nodes and is none of them"""
    nodes: dict[str, NodeSpec]
    """Every element under the pipeline by key, bins before their children"""
    links: list[LinkSpec]


class SetChangeSpec(_Spec):
    """A property set: `path` went from `old` to `new`."""

    kind: Literal["set"] = "set"
    label: str
    """What the change did, in a few words for a person: `set f.caps`"""
    origin: str | None = None
    """Who made it, as the `origin` context variable said then: `assistant`, or None"""
    path: str
    """The property's path, as it was set: an alias stays one"""
    old: JsonValue
    new: JsonValue
    """The values before and after, as [`Player.get`][mixtape.Player.get] returns them"""


class ElementSnapshot(_Spec):
    """An element as a change takes it away or puts it in, to make it again: its factory, its
    name, and its properties that differ from the factory's defaults, as
    [`Player.get`][mixtape.Player.get] reads them."""

    factory: str
    name: str
    properties: dict[str, JsonValue] = Field(default_factory=dict)
    sink_pad: str | None = None
    """The pad the data comes in by: `sink`, or a request pad such as a muxer's `video_0`"""
    src_pad: str | None = None
    """The pad the data goes out by, None for a sink"""


class PadRef(_Spec):
    """A pad, by its element's name in the change's bin and its own name."""

    element: str | None
    """None for the inside of a ghost pad of the bin itself, named `pad`"""
    pad: str


class _ChainChange(_Spec):
    """A chain of elements between two linked pads: `upstream`, a src pad, and `downstream`,
    the sink pad it fed before the chain came, or feeds once the chain is gone."""

    label: str
    origin: str | None = None
    bin: str | None = None
    """The key of the bin the elements are in, None for the pipeline"""
    upstream: PadRef
    downstream: PadRef
    elements: list[ElementSnapshot]
    """The chain, in the order the data goes through it"""


class InsertChangeSpec(_ChainChange):
    """An `insert`: `elements` came between `upstream` and `downstream`."""

    kind: Literal["insert"] = "insert"


class RemoveChangeSpec(_ChainChange):
    """A `remove`: `elements` went, and `upstream` feeds `downstream`."""

    kind: Literal["remove"] = "remove"


class ReplaceChangeSpec(_ChainChange):
    """A `replace`: `by` took the place of `elements` between `upstream` and `downstream`."""

    kind: Literal["replace"] = "replace"
    by: list[ElementSnapshot]


class _BranchChange(_Spec):
    """A chain that ends in a sink, fed by a request pad of a tee: `tee` is that pad, made
    from the tee's pad template `template`."""

    label: str
    origin: str | None = None
    bin: str | None = None
    """The key of the bin the elements are in, None for the pipeline"""
    tee: PadRef
    template: str
    elements: list[ElementSnapshot]


class BranchChangeSpec(_BranchChange):
    """A `branch`: `elements` came on a new pad of the tee."""

    kind: Literal["branch"] = "branch"


class PruneChangeSpec(_BranchChange):
    """A `prune`: `elements` went, and the tee's pad with them."""

    kind: Literal["prune"] = "prune"


EditChangeSpec = (
    InsertChangeSpec | RemoveChangeSpec | ReplaceChangeSpec | BranchChangeSpec | PruneChangeSpec
)
"""A change of the pipeline's topology"""

ChangeSpec = Annotated[SetChangeSpec | EditChangeSpec, Field(discriminator="kind")]
"""One change in a player's history, told apart by its `kind`"""


class HistorySpec(_Spec):
    """A player's changes, oldest first, as plain data: `changes[:position]` are applied, the
    rest are undone and can be redone."""

    changes: list[ChangeSpec] = Field(default_factory=list)
    position: int = 0


class EditsSpec(_Spec):
    """The changes a player keeps in a file with [`persist`][mixtape.Player.persist], to
    make them again on its next start: the applied ones, oldest first."""

    format_version: Literal[1] = 1
    description: str | None
    """The description the player was built from, which the changes apply to"""
    exposed: list[str] = Field(default_factory=list)
    """The names the [`expose`][mixtape.Player.expose] command exposed"""
    base: list[ChangeSpec] = Field(default_factory=list)
    """The changes older than the history keeps, which can no longer be undone"""
    changes: list[ChangeSpec] = Field(default_factory=list)
    """The applied changes of the history"""
