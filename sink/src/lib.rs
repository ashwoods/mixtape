//! The `mixtape` GStreamer plugin: `mixtapesink` encodes a pipeline's video and audio and
//! streams them to viewers on mixtape's control page.
//!
//! See `README.md` for the element and the wire protocol.
use gst::glib;

mod mixtapesink;
mod protocol;
mod viewer;

fn plugin_init(plugin: &gst::Plugin) -> Result<(), glib::BoolError> {
    mixtapesink::register(plugin)
}

gst::plugin_define!(
    mixtape,
    env!("CARGO_PKG_DESCRIPTION"),
    plugin_init,
    concat!(env!("CARGO_PKG_VERSION"), "-", env!("COMMIT_ID")),
    "MIT/X11",
    env!("CARGO_PKG_NAME"),
    env!("CARGO_PKG_NAME"),
    env!("CARGO_PKG_REPOSITORY"),
    env!("BUILD_REL_DATE")
);
