//! With no H.264 encoder installed, `h264` viewers are refused and `jpeg` still works.
//! Its own test binary: it removes the encoders from this process's registry.
mod common;

use common::*;
use gst::prelude::*;
use std::time::Duration;

#[test]
fn h264_is_refused_and_jpeg_works() {
    init();
    let registry = gst::Registry::get();
    for name in ["vtenc_h264_hw", "vtenc_h264", "x264enc", "openh264enc"] {
        if let Some(feature) = registry.lookup_feature(name) {
            registry.remove_feature(&feature);
        }
    }
    let p = Pipeline::launch("videotestsrc is-live=true ! mixtapesink name=s");
    p.play();
    assert_eq!(p.sink().property::<String>("encoder"), "");
    assert!(p.child("h264enc").is_none());

    assert_eq!(p.try_connect("h264", true), -1);
    let warning = p
        .pipeline
        .bus()
        .unwrap()
        .timed_pop_filtered(
            gst::ClockTime::from_seconds(5),
            &[gst::MessageType::Warning],
        )
        .expect("a warning");
    let gst::MessageView::Warning(warning) = warning.view() else {
        unreachable!()
    };
    let text = warning.error().to_string();
    assert!(
        text.contains("x264enc") && text.contains("vtenc_h264"),
        "{text}"
    );
    assert_eq!(p.viewers(), 0);

    let mut r = p.connect("jpeg", false);
    let messages = r.read_until(Duration::from_secs(10), |m| {
        m.iter().any(|m| m.kind == VIDEO)
    });
    assert_eq!(messages[0].json()["video"]["codec"], "jpeg");
    let video = messages.iter().find(|m| m.kind == VIDEO).unwrap();
    assert_eq!(&video.payload[..2], &[0xff, 0xd8]);
}
