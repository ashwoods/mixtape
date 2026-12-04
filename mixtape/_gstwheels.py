"""GStreamer's PyPI wheels (`mixtape[gst]`, on macOS), and the quirks of theirs mixtape works
around. Nothing here imports GStreamer.

The wheels set GStreamer up from a `.pth` file, which Python runs at every start: it prepends the
wheels' folders to the variables GStreamer and PyGObject read, and puts the `gi` folder on
`sys.path`. It prepends them to what the process inherited, so a Python started from another one
has its single-path variables doubled (`a:a`): GStreamer cannot start its plugin scanner and loads
every plugin into the process, it writes its registry to a folder named after both paths, and
`gi` is not found once the child sets PYTHONPATH. The wheels also set `GST_PLUGIN_PATH_1_0`,
which GStreamer reads instead of `GST_PLUGIN_PATH`. Seen in gstreamer-libs 1.28.9, not reported
upstream.

`repair()` keeps the first path and hands it on under the name without `_1_0`, which GStreamer
reads when the other is not set: the `.pth` of a child then sets the `_1_0` one afresh, also in
a child that starts GStreamer before it imports mixtape, or never imports it.
"""

import importlib.util
import logging
import os
import sys
from pathlib import Path

logger = logging.getLogger("mixtape.player")  # it warns when the player starts GStreamer

SINGLE_PATHS = {
    "GST_REGISTRY_1_0": "GST_REGISTRY",
    "GST_PLUGIN_SCANNER_1_0": "GST_PLUGIN_SCANNER",
    "GST_PYTHONPATH_1_0": None,  # read by the wheels' .pth and gst-python's plugin loader only
}
"""The variables the wheels set that hold one path, not a list, and the name GStreamer reads
when they are not set"""


def installed() -> bool:
    """Whether this Python runs GStreamer from the wheels: their `.pth` imports gstreamer_libs."""
    return "gstreamer_libs" in sys.modules


def repair() -> None:
    """Undo the doubling of a nested start, keep it from happening in the children of this
    process, and put `GST_PLUGIN_PATH` before the wheels' plugin folders: before anything
    initialises GStreamer. It changes nothing without the wheels."""
    if not installed():
        return
    for key, fallback in SINGLE_PATHS.items():
        value = os.environ.pop(key, "")
        if not value:
            continue
        first = value.split(os.pathsep, 1)[0]
        if fallback:
            os.environ[fallback] = first
        elif value != first:  # GST_PYTHONPATH_1_0, which the .pth appended to sys.path
            if value in sys.path:
                sys.path.remove(value)
            if first not in sys.path:
                sys.path.append(first)
    if mine := os.environ.get("GST_PLUGIN_PATH"):
        # a nested start inherits ours and prepends the wheels' folders again
        wheels = os.environ.get("GST_PLUGIN_PATH_1_0", "")
        paths = [*mine.split(os.pathsep), *wheels.split(os.pathsep)]
        os.environ["GST_PLUGIN_PATH_1_0"] = os.pathsep.join(dict.fromkeys(filter(None, paths)))


def first_start() -> bool:
    """Whether GStreamer from the wheels has no registry yet: it then scans every plugin, which
    takes from half a minute to a few minutes on macOS the first time."""
    registry = os.environ.get("GST_REGISTRY_1_0") or os.environ.get("GST_REGISTRY")
    return installed() and registry is not None and not Path(registry).exists()


def programs() -> list[str]:
    """The folder of the wheels' programs, or none without the wheels. The venv's
    `gst-inspect-1.0` and `gst-launch-1.0` are Python scripts that start them and fail with no
    terminal (`termios.error`); the programs need the environment of a Python with the wheels."""
    if not installed():
        return []
    spec = importlib.util.find_spec("gstreamer_cli")
    return [str(Path(spec.origin).parent / "bin")] if spec and spec.origin else []


def announce_first_start() -> None:
    """Warn before GStreamer from the wheels builds its registry, which it does silently."""
    if first_start():
        logger.warning(
            "GStreamer is building its plugin registry: the first start takes up to a few minutes"
        )
