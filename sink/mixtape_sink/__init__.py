"""The `mixtapesink` GStreamer plugin, as a package.

mixtape scans `plugin_dir()` when GStreamer starts, so the element is found without
`GST_PLUGIN_PATH`.
"""

from pathlib import Path

__all__ = ["plugin_dir"]


def plugin_dir() -> str:
    """The folder that holds the plugin file, for `Gst.Registry.scan_path()`."""
    return str(Path(__file__).resolve().parent)
