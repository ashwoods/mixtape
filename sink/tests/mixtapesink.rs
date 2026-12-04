//! mixtapesink in real pipelines, read through the `connect` socket.
mod common;

use common::*;
use gst::prelude::*;
use std::time::{Duration, Instant};

const VIDEO_SRC: &str =
    "videotestsrc is-live=true ! video/x-raw,width=320,height=240,framerate=30/1";
const AUDIO_SRC: &str = "audiotestsrc is-live=true wave=ticks";

fn both() -> Pipeline {
    Pipeline::launch(&format!(
        "{VIDEO_SRC} ! s.video {AUDIO_SRC} ! s.audio mixtapesink name=s"
    ))
}

fn video_only() -> Pipeline {
    Pipeline::launch(&format!("{VIDEO_SRC} ! mixtapesink name=s"))
}

fn pad_names(p: &Pipeline) -> Vec<String> {
    p.sink()
        .pads()
        .iter()
        .map(|p| p.name().to_string())
        .collect()
}

#[test]
fn links_video_audio_and_both() {
    let p = Pipeline::launch("videotestsrc is-live=true ! mixtapesink name=s");
    p.play();
    assert_eq!(pad_names(&p), ["video"]);

    let p = Pipeline::launch("audiotestsrc is-live=true ! mixtapesink name=s");
    p.play();
    assert_eq!(pad_names(&p), ["audio"]);

    let p = Pipeline::launch(
        "mixtapesink name=s videotestsrc is-live=true ! s. audiotestsrc is-live=true ! s.",
    );
    p.play();
    let mut names = pad_names(&p);
    names.sort();
    assert_eq!(names, ["audio", "video"]);
    assert!(p.sink().element_flags().contains(gst::ElementFlags::SINK));

    // One pad of each kind at most.
    assert!(gst::parse::launch("mixtapesink name=s videotestsrc ! s. videotestsrc ! s.").is_err());
}

#[test]
fn releasing_a_pad_tears_its_branch_down() {
    init();
    let sink = gst::ElementFactory::make("mixtapesink").build().unwrap();
    let bin = sink.clone().downcast::<gst::Bin>().unwrap();
    let pad = sink.request_pad_simple("audio").expect("an audio pad");
    assert!(bin.by_name("opusenc").is_some());
    sink.release_request_pad(&pad);
    assert!(bin.by_name("opusenc").is_none());
    assert!(sink.pads().is_empty());
    assert!(
        sink.request_pad_simple("audio").is_some(),
        "requestable again"
    );
}

#[test]
fn releasing_a_pad_while_playing_ends_the_viewers() {
    let p = both();
    p.play();
    let mut r = p.connect("h264", true);
    r.read_until(Duration::from_secs(10), |m| {
        m.iter().any(|m| m.kind == AUDIO)
    });

    let sink = p.sink();
    let pad = sink.static_pad("audio").unwrap();
    pad.peer().unwrap().unlink(&pad).unwrap();
    sink.release_request_pad(&pad);
    assert_eq!(p.viewers(), 0);
    assert!(p.child("opusenc").is_none());
    while r.next().is_some() {}

    // The video branch goes on, for a new viewer.
    let mut r = p.connect("h264", true);
    let messages = r.read_until(Duration::from_secs(10), |m| {
        m.iter().any(|m| m.kind == VIDEO)
    });
    assert_eq!(messages[0].json()["audio"], serde_json::Value::Null);
    assert!(messages.iter().any(|m| m.kind == VIDEO));
}

#[test]
fn a_new_viewer_starts_at_a_forced_keyframe() {
    let p = video_only();
    p.play();
    let mut first = p.connect("h264", false);
    let start = Instant::now();
    let messages = first.read_until(Duration::from_secs(10), |_| {
        start.elapsed() >= Duration::from_millis(700)
    });
    let begin = messages.iter().find(|m| m.kind == VIDEO).unwrap().timestamp;

    // Keyframes come every 60 frames (2 s); the second viewer's comes on request.
    let mut second = p.connect("h264", false);
    let messages = second.read_until(Duration::from_secs(10), |m| {
        m.iter().any(|m| m.kind == VIDEO)
    });
    let video = messages.iter().find(|m| m.kind == VIDEO).unwrap();
    assert!(video.key);
    let after = video.timestamp - begin;
    assert!(
        after < 1_500_000,
        "the second viewer's keyframe came {after} µs in"
    );
}

#[test]
fn a_viewer_gets_config_keyframe_and_opus() {
    let p = both();
    p.play();
    let mut r = p.connect("h264", true);
    let messages = r.read_until(Duration::from_secs(10), |m| {
        m.iter().filter(|m| m.kind == VIDEO).count() >= 30
            && m.iter().filter(|m| m.kind == AUDIO).count() >= 50
    });

    assert_eq!(messages[0].kind, CONFIG, "config comes first");
    let videos: Vec<_> = messages.iter().filter(|m| m.kind == VIDEO).collect();
    let audios: Vec<_> = messages.iter().filter(|m| m.kind == AUDIO).collect();
    assert!(videos.len() >= 30 && audios.len() >= 50);

    // The first video message is a keyframe with its SPS and PPS, before any delta.
    let first = videos[0];
    assert!(first.key);
    let types = nal_types(&first.payload);
    let idr = types.iter().position(|&t| t == 5).expect("an IDR slice");
    assert!(
        types[..idr].contains(&7) && types[..idr].contains(&8),
        "{types:?}"
    );
    assert!(videos.iter().skip(1).any(|m| !m.key), "delta frames follow");

    // The config before the first video message describes it.
    let first_video = messages.iter().position(|m| m.kind == VIDEO).unwrap();
    let config = messages[..first_video]
        .iter()
        .rev()
        .find(|m| m.kind == CONFIG)
        .unwrap()
        .json();
    assert_eq!(config["protocol"], 1);
    assert_eq!(config["video"]["width"], 320);
    assert_eq!(config["video"]["height"], 240);
    let last = messages
        .iter()
        .rev()
        .find(|m| m.kind == CONFIG)
        .unwrap()
        .json();
    assert_eq!(
        last["audio"],
        serde_json::json!({"codec": "opus", "sampleRate": 48000, "numberOfChannels": 1})
    );

    // Opus packets of 20 ms (the first is shorter by the encoder's pre-skip).
    for a in &audios {
        assert!(a.key && !a.payload.is_empty());
    }
    assert!(audios[1..].iter().all(|a| a.duration == 20_000));

    // One timeline: the first audio and video are close (the live sources start and
    // run with up to ~150 ms of scheduling jitter on a loaded machine); each kind rises.
    let gap = (videos[0].timestamp - audios[0].timestamp).abs();
    assert!(gap <= 300_000, "first video and audio {gap} µs apart");
    for kind in [&videos, &audios] {
        assert!(kind.windows(2).all(|w| w[1].timestamp > w[0].timestamp));
    }
    assert!(videos[0].timestamp > 0);
}

#[test]
fn no_viewer_no_encoding() {
    let p = both();
    let h264 = p.count_buffers("h264enc");
    let jpeg = p.count_buffers("jpegenc");
    let opus = p.count_buffers("opusenc");
    p.play();
    std::thread::sleep(Duration::from_secs(1));
    assert_eq!(h264.load(std::sync::atomic::Ordering::SeqCst), 0);
    assert_eq!(jpeg.load(std::sync::atomic::Ordering::SeqCst), 0);
    assert_eq!(opus.load(std::sync::atomic::Ordering::SeqCst), 0);

    // The probes do count once a viewer opens the valves.
    let mut r = p.connect("h264", true);
    r.read_until(Duration::from_secs(10), |m| {
        m.iter().any(|m| m.kind == VIDEO) && m.iter().any(|m| m.kind == AUDIO)
    });
    assert!(h264.load(std::sync::atomic::Ordering::SeqCst) > 0);
    assert!(opus.load(std::sync::atomic::Ordering::SeqCst) > 0);
    assert_eq!(jpeg.load(std::sync::atomic::Ordering::SeqCst), 0);
}

#[test]
fn a_non_live_source_plays_in_real_time() {
    let p = Pipeline::launch(
        "videotestsrc num-buffers=30 ! video/x-raw,framerate=30/1 ! mixtapesink name=s",
    );
    let bus = p.pipeline.bus().unwrap();
    let start = Instant::now();
    p.play();
    let msg = bus
        .timed_pop_filtered(
            gst::ClockTime::from_seconds(10),
            &[gst::MessageType::Eos, gst::MessageType::Error],
        )
        .expect("EOS");
    assert_eq!(msg.type_(), gst::MessageType::Eos, "{msg:?}");
    let took = start.elapsed();
    assert!(
        took >= Duration::from_millis(800) && took < Duration::from_secs(5),
        "{took:?}"
    );
}

#[test]
fn a_stalled_viewer_blocks_nobody_and_resumes_at_a_keyframe() {
    let p = video_only();
    p.play();
    let mut stalled = p.connect("h264", false);
    let mut reader = p.connect("h264", false);

    // The other viewer keeps getting frames while the first reads nothing.
    let start = Instant::now();
    let messages = reader.read_until(Duration::from_secs(10), |_| {
        start.elapsed() >= Duration::from_secs(3)
    });
    let videos: Vec<_> = messages.iter().filter(|m| m.kind == VIDEO).collect();
    assert!(videos.len() >= 45, "{} frames in 3 s", videos.len());
    let span = videos.last().unwrap().timestamp - videos[0].timestamp;
    assert!(span >= 2_000_000, "{span} µs of video in 3 s");

    // The stalled viewer catches up: after its gap, video resumes at a keyframe.
    let messages = stalled.read_until(Duration::from_secs(10), |m| {
        let v: Vec<_> = m.iter().filter(|m| m.kind == VIDEO).collect();
        v.windows(2)
            .position(|w| w[1].timestamp - w[0].timestamp > 1_000_000)
            .is_some_and(|i| v.len() > i + 5)
    });
    let videos: Vec<_> = messages.iter().filter(|m| m.kind == VIDEO).collect();
    assert!(videos[0].key);
    let gap = videos
        .windows(2)
        .position(|w| w[1].timestamp - w[0].timestamp > 1_000_000)
        .expect("a gap in the stalled viewer's video");
    assert!(
        videos[gap + 1].key,
        "the first frame after the gap is a keyframe"
    );
    assert!(nal_types(&videos[gap + 1].payload).contains(&7));
    assert_eq!(p.viewers(), 2);
}

#[test]
fn a_jpeg_viewer_gets_jpeg() {
    let p = video_only();
    p.play();
    let mut r = p.connect("jpeg", true);
    let messages = r.read_until(Duration::from_secs(10), |m| {
        m.iter().filter(|m| m.kind == VIDEO).count() >= 5
    });
    assert_eq!(messages[0].kind, CONFIG);
    assert_eq!(
        messages[0].json(),
        serde_json::json!({
            "protocol": 1,
            "video": {"codec": "jpeg", "width": 320, "height": 240},
            "audio": null,
        })
    );
    let videos: Vec<_> = messages.iter().filter(|m| m.kind == VIDEO).collect();
    assert!(videos.len() >= 5);
    for v in videos {
        assert!(v.key);
        assert_eq!(&v.payload[..2], &[0xff, 0xd8]);
    }
}

#[test]
fn closing_the_socket_removes_the_viewer() {
    let p = video_only();
    p.play();
    let valve = p.child("h264_valve").unwrap();
    assert!(valve.property::<bool>("drop"));
    let mut r = p.connect("h264", false);
    r.read_until(Duration::from_secs(10), |m| {
        m.iter().any(|m| m.kind == VIDEO)
    });
    assert_eq!(p.viewers(), 1);
    assert!(!valve.property::<bool>("drop"));

    drop(r);
    assert!(eventually(Duration::from_secs(5), || p.viewers() == 0));
    assert!(valve.property::<bool>("drop"));
}

#[test]
fn the_codec_string_matches_the_sps() {
    let p = video_only();
    p.play();
    let mut r = p.connect("h264", false);
    let messages = r.read_until(Duration::from_secs(10), |m| {
        m.iter().any(|m| m.kind == VIDEO)
    });
    let config = messages[0].json();
    let codec = config["video"]["codec"].as_str().unwrap().to_owned();
    let key = messages.iter().find(|m| m.kind == VIDEO).unwrap();
    let au = &key.payload;
    let sps = (0..au.len() - 4)
        .find(|&i| au[i..i + 3] == [0, 0, 1] && au[i + 3] & 0x1f == 7)
        .map(|i| &au[i + 4..i + 7])
        .expect("an SPS");
    assert_eq!(
        codec,
        format!("avc1.{:02x}{:02x}{:02x}", sps[0], sps[1], sps[2])
    );
    assert!(codec.len() == 11 && codec[5..].chars().all(|c| c.is_ascii_hexdigit()));
    let encoder: String = p.sink().property("encoder");
    assert!(!encoder.is_empty());
}

#[test]
fn null_ends_the_viewers() {
    let p = both();
    p.play();
    let mut reading = p.connect("h264", true);
    let mut stalled = p.connect("jpeg", true);
    reading.read_until(Duration::from_secs(10), |m| {
        m.iter().any(|m| m.kind == VIDEO)
    });
    std::thread::sleep(Duration::from_secs(1));
    assert_eq!(p.viewers(), 2);

    let start = Instant::now();
    p.pipeline.set_state(gst::State::Null).unwrap();
    assert!(
        start.elapsed() < Duration::from_secs(3),
        "{:?}",
        start.elapsed()
    );
    // NULL joined the writer threads; both readers reach EOF.
    assert_eq!(p.viewers(), 0);
    while reading.next().is_some() {}
    while stalled.next().is_some() {}
}
