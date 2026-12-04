use gst::glib;
use gst::prelude::*;

mod imp;

glib::wrapper! {
    /// A bin that encodes its `video` and `audio` pads and streams them to viewers.
    pub struct MixtapeSink(ObjectSubclass<imp::MixtapeSink>) @extends gst::Bin, gst::Element, gst::Object, @implements gst::ChildProxy;
}

pub fn register(plugin: &gst::Plugin) -> Result<(), glib::BoolError> {
    gst::Element::register(
        Some(plugin),
        "mixtapesink",
        gst::Rank::NONE,
        MixtapeSink::static_type(),
    )
}
