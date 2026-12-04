//! `mixtapesink`: a bin with request pads `video` and `audio`.
//!
//! ```text
//! video: clocksync ! queue ! tee ─ valve ! videoconvert ! caps ! <h264 encoder> ! h264parse ! caps ! appsink
//!                                └ valve ! videoconvert ! jpegenc ! appsink
//! audio: clocksync ! queue ! valve ! audioconvert ! audioresample ! caps ! opusenc ! appsink
//! ```
//!
//! `clocksync` paces each branch by the pipeline clock, even with no viewer. The leaky
//! queue after it keeps a slow encoder from holding up the pipeline. Each valve is open
//! only while a viewer wants its output, so with no viewer nothing is encoded.
use crate::protocol::{self, AudioConfig, VideoConfig};
use crate::viewer::{self, Message, VideoWant, Viewer};
use gst::glib;
use gst::prelude::*;
use gst::subclass::prelude::*;
use std::os::fd::IntoRawFd;
use std::os::unix::net::UnixStream;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, LazyLock, Mutex, MutexGuard};
use std::thread::JoinHandle;

static CAT: LazyLock<gst::DebugCategory> = LazyLock::new(|| {
    gst::DebugCategory::new(
        "mixtapesink",
        gst::DebugColorFlags::empty(),
        Some("mixtape sink"),
    )
});

/// The H.264 encoders, in the order of preference.
const H264_ENCODERS: [&str; 4] = ["vtenc_h264_hw", "vtenc_h264", "x264enc", "openh264enc"];

/// Keyframes at least every this many frames.
const KEYFRAME_INTERVAL: u32 = 60;

fn find_h264_encoder() -> Option<&'static str> {
    H264_ENCODERS
        .into_iter()
        .find(|name| gst::ElementFactory::find(name).is_some())
}

fn make(factory: &str, name: &str) -> Result<gst::Element, glib::BoolError> {
    gst::ElementFactory::make(factory).name(name).build()
}

fn make_h264_encoder(factory: &str) -> Result<gst::Element, glib::BoolError> {
    let encoder = make(factory, "h264enc")?;
    match factory {
        "vtenc_h264_hw" | "vtenc_h264" => {
            encoder.set_property("realtime", true);
            encoder.set_property("allow-frame-reordering", false);
            encoder.set_property("max-keyframe-interval", KEYFRAME_INTERVAL as i32);
        }
        "x264enc" => {
            encoder.set_property_from_str("tune", "zerolatency");
            encoder.set_property_from_str("speed-preset", "ultrafast");
            encoder.set_property("key-int-max", KEYFRAME_INTERVAL);
            encoder.set_property("bitrate", 2000u32);
        }
        _ => {}
    }
    Ok(encoder)
}

fn queue(name: &str) -> Result<gst::Element, glib::BoolError> {
    let queue = make("queue", name)?;
    queue.set_property_from_str("leaky", "downstream");
    queue.set_property("max-size-bytes", 0u32);
    Ok(queue)
}

fn valve(name: &str) -> Result<gst::Element, glib::BoolError> {
    let valve = make("valve", name)?;
    valve.set_property("drop", true);
    // Caps, segments and EOS pass a closed valve: encoders are ready when it opens, and
    // EOS reaches the appsinks with no viewer.
    valve.set_property_from_str("drop-mode", "forward-sticky-events");
    Ok(valve)
}

/// An appsink that hands each sample to `on_sample`, in its streaming thread.
fn appsink(
    obj: &super::MixtapeSink,
    name: &str,
    on_sample: fn(&MixtapeSink, &gst::Sample),
) -> gst::Element {
    let sink = gst_app::AppSink::builder()
        .name(name)
        .sync(false)
        .async_(false)
        .enable_last_sample(false)
        .max_buffers(1)
        .build();
    let weak = obj.downgrade();
    sink.set_callbacks(
        gst_app::AppSinkCallbacks::builder()
            .new_sample(move |sink| {
                let sample = sink.pull_sample().map_err(|_| gst::FlowError::Eos)?;
                if let Some(obj) = weak.upgrade() {
                    on_sample(obj.imp(), &sample);
                }
                Ok(gst::FlowSuccess::Ok)
            })
            .build(),
    );
    sink.upcast()
}

/// The running time of a sample's buffer in µs, and its duration in µs (0 if unknown).
fn timing(sample: &gst::SampleRef) -> Option<(i64, u32)> {
    let buffer = sample.buffer()?;
    let segment = sample.segment()?.downcast_ref::<gst::ClockTime>()?;
    let running = match segment.to_running_time_full(buffer.pts()?)? {
        gst::Signed::Positive(t) => t.useconds() as i64,
        gst::Signed::Negative(t) => -(t.useconds() as i64),
    };
    let duration = buffer
        .duration()
        .map_or(0, |d| d.useconds().min(u32::MAX as u64) as u32);
    Some((running, duration))
}

fn caps_int(sample: &gst::SampleRef, field: &str) -> Option<i32> {
    sample.caps()?.structure(0)?.get::<i32>(field).ok()
}

struct VideoBranch {
    pad: gst::GhostPad,
    elements: Vec<gst::Element>,
    /// None when no H.264 encoder is installed.
    h264_valve: Option<gst::Element>,
    jpeg_valve: gst::Element,
    /// Set to have the H.264 encoder make a keyframe soon.
    keyframe_wanted: Arc<AtomicBool>,
}

struct AudioBranch {
    pad: gst::GhostPad,
    elements: Vec<gst::Element>,
    valve: gst::Element,
}

struct ViewerEntry {
    id: u64,
    viewer: Arc<Viewer>,
    socket: UnixStream,
    thread: Option<JoinHandle<()>>,
}

impl ViewerEntry {
    /// Ends the viewer: its writer stops, and the reader gets EOF.
    fn close(&mut self) {
        self.viewer.close();
        let _ = self.socket.shutdown(std::net::Shutdown::Both);
    }
}

impl Drop for ViewerEntry {
    fn drop(&mut self) {
        self.close();
    }
}

#[derive(Default)]
struct State {
    video: Option<VideoBranch>,
    audio: Option<AudioBranch>,
    /// The H.264 encoder factory of the video branch.
    encoder: Option<&'static str>,
    viewers: Vec<ViewerEntry>,
    next_id: u64,
    h264: Option<VideoConfig>,
    jpeg: Option<VideoConfig>,
    audio_config: Option<AudioConfig>,
}

impl State {
    /// The config message for a viewer, from what is known so far.
    fn config_for(&self, viewer: &Viewer) -> Vec<u8> {
        let video = match (viewer.video, &self.video) {
            (VideoWant::H264, Some(_)) => self.h264.as_ref(),
            (VideoWant::Jpeg, Some(_)) => self.jpeg.as_ref(),
            _ => None,
        };
        let audio = match (viewer.audio, &self.audio) {
            (true, Some(_)) => self.audio_config.as_ref(),
            _ => None,
        };
        protocol::config(video, audio)
    }

    /// Opens each valve that a viewer wants, and closes the others.
    fn update_valves(&self) {
        let wants = |f: &dyn Fn(&Viewer) -> bool| self.viewers.iter().any(|e| f(&e.viewer));
        if let Some(video) = &self.video {
            if let Some(valve) = &video.h264_valve {
                valve.set_property("drop", !wants(&|v| v.video == VideoWant::H264));
            }
            let jpeg = wants(&|v| v.video == VideoWant::Jpeg);
            video.jpeg_valve.set_property("drop", !jpeg);
        }
        if let Some(audio) = &self.audio {
            audio.valve.set_property("drop", !wants(&|v| v.audio));
        }
    }
}

#[derive(Default)]
pub struct MixtapeSink {
    state: Mutex<State>,
}

impl MixtapeSink {
    fn lock(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// Adds a branch's elements to the bin, links them with `link` and exposes the sink
    /// pad of the first as the ghost pad `pad_name`. On failure the bin is as it was.
    fn add_branch(
        &self,
        elements: &[&gst::Element],
        pad_name: &str,
        link: impl FnOnce() -> Result<(), glib::BoolError>,
    ) -> Result<gst::GhostPad, glib::BoolError> {
        self.obj().add_many(elements)?;
        let pad = link().and_then(|()| self.expose(elements, pad_name));
        if pad.is_err() {
            for element in elements {
                let _ = element.set_state(gst::State::Null);
            }
            let _ = self.obj().remove_many(elements);
        }
        pad
    }

    fn expose(
        &self,
        elements: &[&gst::Element],
        pad_name: &str,
    ) -> Result<gst::GhostPad, glib::BoolError> {
        let obj = self.obj();
        let target = elements[0]
            .static_pad("sink")
            .ok_or_else(|| glib::bool_error!("no sink pad"))?;
        let pad = gst::GhostPad::builder_with_target(&target)?
            .name(pad_name)
            .build();
        for element in elements {
            element.sync_state_with_parent()?;
        }
        if obj.current_state() > gst::State::Null {
            pad.set_active(true)?;
        }
        obj.add_pad(&pad)?;
        Ok(pad)
    }

    fn build_video(&self) -> Result<(VideoBranch, Option<&'static str>), glib::BoolError> {
        let clocksync = make("clocksync", "video_clocksync")?;
        clocksync.set_property("sync", true);
        let queue = queue("video_queue")?;
        queue.set_property("max-size-buffers", 3u32);
        queue.set_property("max-size-time", 0u64);
        let tee = make("tee", "video_tee")?;

        let jpeg_valve = valve("jpeg_valve")?;
        let jpeg_convert = make("videoconvert", "jpeg_convert")?;
        let jpegenc = make("jpegenc", "jpegenc")?;
        let jpeg_sink = appsink(&self.obj(), "jpeg_sink", Self::on_jpeg);

        let mut elements = vec![clocksync, queue, tee.clone()];
        let jpeg = [jpeg_valve.clone(), jpeg_convert, jpegenc, jpeg_sink];
        elements.extend_from_slice(&jpeg);

        let keyframe_wanted = Arc::new(AtomicBool::new(false));
        let encoder = find_h264_encoder();
        let mut h264_valve = None;
        let mut h264 = Vec::new();
        if let Some(factory) = encoder {
            let valve = valve("h264_valve")?;
            let convert = make("videoconvert", "h264_convert")?;
            // 8-bit 4:2:0, which browsers decode: given the choice, x264enc takes Y444_10LE
            // and encodes High 4:4:4.
            let raw = make("capsfilter", "h264_raw_caps")?;
            raw.set_property(
                "caps",
                gst::Caps::builder("video/x-raw")
                    .field("format", gst::List::new(["I420", "NV12"]))
                    .build(),
            );
            let encoder = make_h264_encoder(factory)?;
            let parse = make("h264parse", "h264parse")?;
            parse.set_property("config-interval", -1i32);
            let caps = make("capsfilter", "h264_caps")?;
            caps.set_property(
                "caps",
                gst::Caps::builder("video/x-h264")
                    .field("stream-format", "byte-stream")
                    .field("alignment", "au")
                    .build(),
            );
            let sink = appsink(&self.obj(), "h264_sink", Self::on_h264);
            // A downstream force-key-unit event, ahead of the next buffer into the encoder.
            let wanted = keyframe_wanted.clone();
            valve
                .static_pad("src")
                .ok_or_else(|| glib::bool_error!("valve without src pad"))?
                .add_probe(gst::PadProbeType::BUFFER, move |pad, _| {
                    if wanted.swap(false, Ordering::AcqRel) {
                        gst::debug!(CAT, obj = pad, "asking the encoder for a keyframe");
                        pad.push_event(
                            gst_video::DownstreamForceKeyUnitEvent::builder()
                                .all_headers(true)
                                .build(),
                        );
                    }
                    gst::PadProbeReturn::Ok
                });
            h264 = vec![valve.clone(), convert, raw, encoder, parse, caps, sink];
            elements.extend_from_slice(&h264);
            h264_valve = Some(valve);
        }

        let refs: Vec<&gst::Element> = elements.iter().collect();
        let pad = self.add_branch(&refs, "video", || {
            gst::Element::link_many(&refs[..3])?;
            tee.link(&jpeg[0])?;
            gst::Element::link_many(&jpeg)?;
            if !h264.is_empty() {
                tee.link(&h264[0])?;
                gst::Element::link_many(&h264)?;
            }
            Ok(())
        })?;
        Ok((
            VideoBranch {
                pad,
                elements,
                h264_valve,
                jpeg_valve,
                keyframe_wanted,
            },
            encoder,
        ))
    }

    fn build_audio(&self) -> Result<AudioBranch, glib::BoolError> {
        let clocksync = make("clocksync", "audio_clocksync")?;
        clocksync.set_property("sync", true);
        let queue = queue("audio_queue")?;
        queue.set_property("max-size-buffers", 0u32);
        queue.set_property("max-size-time", 200 * gst::ClockTime::MSECOND.nseconds());
        let valve = valve("audio_valve")?;
        let convert = make("audioconvert", "audio_convert")?;
        let resample = make("audioresample", "audio_resample")?;
        let caps = make("capsfilter", "audio_caps")?;
        caps.set_property(
            "caps",
            gst::Caps::builder("audio/x-raw")
                .field("rate", protocol::SAMPLE_RATE as i32)
                .field("channels", gst::IntRange::new(1, 2))
                .build(),
        );
        // One Opus packet per buffer, of 20 ms (opusenc's default frame size).
        let opusenc = make("opusenc", "opusenc")?;
        let sink = appsink(&self.obj(), "audio_sink", Self::on_audio);
        let elements = vec![
            clocksync,
            queue,
            valve.clone(),
            convert,
            resample,
            caps,
            opusenc,
            sink,
        ];
        let refs: Vec<&gst::Element> = elements.iter().collect();
        let pad = self.add_branch(&refs, "audio", || gst::Element::link_many(&refs))?;
        Ok(AudioBranch {
            pad,
            elements,
            valve,
        })
    }

    fn on_h264(&self, sample: &gst::Sample) {
        let (Some((timestamp, duration)), Some(buffer)) = (timing(sample), sample.buffer()) else {
            return;
        };
        let Ok(map) = buffer.map_readable() else {
            return;
        };
        let key = !buffer.flags().contains(gst::BufferFlags::DELTA_UNIT);
        let mut state = self.lock();
        if key
            && let (Some(codec), Some(width), Some(height)) = (
                protocol::h264_codec(&map),
                caps_int(sample, "width"),
                caps_int(sample, "height"),
            )
        {
            state.h264 = Some(VideoConfig {
                codec,
                width,
                height,
            });
        }
        if state.h264.is_none() {
            return;
        }
        let message: Message = Arc::new(protocol::media(
            protocol::VIDEO,
            key,
            timestamp,
            duration,
            &map,
        ));
        let mut keyframe = false;
        for entry in state
            .viewers
            .iter()
            .filter(|e| e.viewer.video == VideoWant::H264)
        {
            let config = state.config_for(&entry.viewer);
            keyframe |= entry.viewer.offer_video(&message, key, &config);
        }
        if keyframe && let Some(video) = &state.video {
            video.keyframe_wanted.store(true, Ordering::Release);
        }
    }

    fn on_jpeg(&self, sample: &gst::Sample) {
        let (Some((timestamp, duration)), Some(buffer)) = (timing(sample), sample.buffer()) else {
            return;
        };
        let Ok(map) = buffer.map_readable() else {
            return;
        };
        let mut state = self.lock();
        if let (Some(width), Some(height)) = (caps_int(sample, "width"), caps_int(sample, "height"))
        {
            state.jpeg = Some(VideoConfig {
                codec: "jpeg".into(),
                width,
                height,
            });
        }
        if state.jpeg.is_none() {
            return;
        }
        let message: Message = Arc::new(protocol::media(
            protocol::VIDEO,
            true,
            timestamp,
            duration,
            &map,
        ));
        for entry in state
            .viewers
            .iter()
            .filter(|e| e.viewer.video == VideoWant::Jpeg)
        {
            let config = state.config_for(&entry.viewer);
            entry.viewer.offer_video(&message, true, &config);
        }
    }

    fn on_audio(&self, sample: &gst::Sample) {
        let (Some((timestamp, duration)), Some(buffer)) = (timing(sample), sample.buffer()) else {
            return;
        };
        let Ok(map) = buffer.map_readable() else {
            return;
        };
        let mut state = self.lock();
        if let Some(channels) = caps_int(sample, "channels") {
            state.audio_config = Some(AudioConfig { channels });
        }
        if state.audio_config.is_none() {
            return;
        }
        let message: Message = Arc::new(protocol::media(
            protocol::AUDIO,
            true,
            timestamp,
            duration,
            &map,
        ));
        for entry in state.viewers.iter().filter(|e| e.viewer.audio) {
            let config = state.config_for(&entry.viewer);
            entry.viewer.offer_audio(&message, &config);
        }
    }

    /// The `connect` action signal: a new viewer, as the caller's end of a socket pair.
    fn connect(&self, video: &str, audio: bool) -> i32 {
        let Some(want) = VideoWant::parse(video) else {
            gst::element_imp_warning!(
                self,
                gst::CoreError::Failed,
                ("connect: video must be \"h264\", \"jpeg\" or \"none\", not {video:?}")
            );
            return -1;
        };
        let mut state = self.lock();
        if want == VideoWant::H264 {
            let available = match &state.video {
                Some(branch) => branch.h264_valve.is_some(),
                None => find_h264_encoder().is_some(),
            };
            if !available {
                drop(state);
                gst::element_imp_warning!(
                    self,
                    gst::CoreError::MissingPlugin,
                    (
                        "connect: no H.264 encoder; install one of {}, or ask for \"jpeg\"",
                        H264_ENCODERS.join(", ")
                    )
                );
                return -1;
            }
        }
        let sockets = UnixStream::pair().and_then(|(ours, theirs)| {
            viewer::prepare(&ours)?;
            Ok((ours.try_clone()?, ours, theirs))
        });
        let (socket, stream, theirs) = match sockets {
            Ok(sockets) => sockets,
            Err(err) => {
                drop(state);
                gst::element_imp_warning!(
                    self,
                    gst::ResourceError::Failed,
                    ("connect: no socket: {err}")
                );
                return -1;
            }
        };
        let id = state.next_id;
        state.next_id += 1;
        let viewer = Arc::new(Viewer::new(want, audio));
        let weak = self.obj().downgrade();
        let thread = viewer::spawn(
            viewer.clone(),
            stream,
            format!("mixtape-viewer-{id}"),
            move || {
                if let Some(obj) = weak.upgrade() {
                    obj.imp().remove_viewer(id);
                }
            },
        );
        let thread = match thread {
            Ok(thread) => thread,
            Err(err) => {
                drop(state);
                gst::element_imp_warning!(
                    self,
                    gst::ResourceError::Failed,
                    ("connect: no writer thread: {err}")
                );
                return -1;
            }
        };
        state.viewers.push(ViewerEntry {
            id,
            viewer,
            socket,
            thread: Some(thread),
        });
        state.update_valves();
        if want == VideoWant::H264
            && let Some(video) = &state.video
        {
            video.keyframe_wanted.store(true, Ordering::Release);
        }
        gst::info!(
            CAT,
            imp = self,
            "viewer {id} connected: video {video}, audio {audio}"
        );
        drop(state);
        self.obj().notify("viewers");
        theirs.into_raw_fd()
    }

    /// Removes a viewer whose reader went away.
    fn remove_viewer(&self, id: u64) {
        let mut state = self.lock();
        let Some(i) = state.viewers.iter().position(|e| e.id == id) else {
            return;
        };
        let entry = state.viewers.remove(i);
        state.update_valves();
        drop(state);
        gst::info!(CAT, imp = self, "viewer {id} gone");
        // Called from the viewer's own thread, which is ending: dropping detaches it.
        drop(entry);
        self.obj().notify("viewers");
    }

    /// Ends every viewer and waits for their threads.
    fn close_all(&self) {
        let mut state = self.lock();
        let entries = std::mem::take(&mut state.viewers);
        state.update_valves();
        drop(state);
        if entries.is_empty() {
            return;
        }
        for mut entry in entries {
            entry.close();
            if let Some(thread) = entry.thread.take() {
                let _ = thread.join();
            }
        }
        self.obj().notify("viewers");
    }

    fn teardown(&self, pad: &gst::GhostPad, elements: &[gst::Element]) {
        let obj = self.obj();
        let _ = pad.set_active(false);
        let _ = obj.remove_pad(pad);
        for element in elements {
            let _ = element.set_state(gst::State::Null);
        }
        let refs: Vec<&gst::Element> = elements.iter().collect();
        let _ = obj.remove_many(&refs);
    }
}

#[glib::object_subclass]
impl ObjectSubclass for MixtapeSink {
    const NAME: &'static str = "GstMixtapeSink";
    type Type = super::MixtapeSink;
    type ParentType = gst::Bin;
}

impl ObjectImpl for MixtapeSink {
    fn constructed(&self) {
        self.parent_constructed();
        let obj = self.obj();
        // The bin is a sink whatever its children are, even before a pad is requested.
        obj.set_suppressed_flags(gst::ElementFlags::SINK | gst::ElementFlags::SOURCE);
        obj.set_element_flags(gst::ElementFlags::SINK);
    }

    fn properties() -> &'static [glib::ParamSpec] {
        static PROPERTIES: LazyLock<Vec<glib::ParamSpec>> = LazyLock::new(|| {
            vec![
                glib::ParamSpecInt::builder("viewers")
                    .nick("Viewers")
                    .blurb("The viewers connected")
                    .minimum(0)
                    .read_only()
                    .build(),
                glib::ParamSpecString::builder("encoder")
                    .nick("Encoder")
                    .blurb("The H.264 encoder factory in use, or empty")
                    .read_only()
                    .build(),
            ]
        });
        PROPERTIES.as_ref()
    }

    fn property(&self, _id: usize, pspec: &glib::ParamSpec) -> glib::Value {
        let state = self.lock();
        match pspec.name() {
            "viewers" => (state.viewers.len() as i32).to_value(),
            "encoder" => state.encoder.unwrap_or("").to_value(),
            _ => unreachable!(),
        }
    }

    fn signals() -> &'static [glib::subclass::Signal] {
        static SIGNALS: LazyLock<Vec<glib::subclass::Signal>> = LazyLock::new(|| {
            vec![
                glib::subclass::Signal::builder("connect")
                    .param_types([String::static_type(), bool::static_type()])
                    .return_type::<i32>()
                    .action()
                    .class_handler(|args| {
                        let obj = args[0].get::<super::MixtapeSink>().ok()?;
                        let video = args[1].get::<Option<String>>().ok().flatten();
                        let audio = args[2].get::<bool>().unwrap_or(false);
                        let fd = obj.imp().connect(video.as_deref().unwrap_or(""), audio);
                        Some(fd.to_value())
                    })
                    .build(),
            ]
        });
        SIGNALS.as_ref()
    }
}

impl GstObjectImpl for MixtapeSink {}

impl ElementImpl for MixtapeSink {
    fn metadata() -> Option<&'static gst::subclass::ElementMetadata> {
        static METADATA: LazyLock<gst::subclass::ElementMetadata> = LazyLock::new(|| {
            gst::subclass::ElementMetadata::new(
                "mixtape sink",
                "Sink/Video/Audio",
                "Streams video (H.264 or JPEG) and Opus audio to viewers on mixtape's control page",
                "mixtape <https://github.com/ashwoods/mixtape>",
            )
        });
        Some(&*METADATA)
    }

    fn pad_templates() -> &'static [gst::PadTemplate] {
        static TEMPLATES: LazyLock<Vec<gst::PadTemplate>> = LazyLock::new(|| {
            let template = |name, caps: &str| {
                gst::PadTemplate::new(
                    name,
                    gst::PadDirection::Sink,
                    gst::PadPresence::Request,
                    &gst::Caps::builder(caps).build(),
                )
                .expect("a valid pad template")
            };
            vec![
                template("video", "video/x-raw"),
                template("audio", "audio/x-raw"),
            ]
        });
        TEMPLATES.as_ref()
    }

    fn request_new_pad(
        &self,
        templ: &gst::PadTemplate,
        _name: Option<&str>,
        _caps: Option<&gst::Caps>,
    ) -> Option<gst::Pad> {
        // Not under our lock: adding the pad emits pad-added, whose handlers may call us.
        // Two requests at once for one pad fail on the second's element names.
        match templ.name_template() {
            "video" if self.lock().video.is_none() => match self.build_video() {
                Ok((branch, encoder)) => {
                    let pad = branch.pad.clone().upcast();
                    let mut state = self.lock();
                    state.encoder = encoder;
                    state.video = Some(branch);
                    state.update_valves();
                    drop(state);
                    self.obj().notify("encoder");
                    Some(pad)
                }
                Err(err) => {
                    gst::error!(CAT, imp = self, "no video branch: {err}");
                    None
                }
            },
            "audio" if self.lock().audio.is_none() => match self.build_audio() {
                Ok(branch) => {
                    let pad = branch.pad.clone().upcast();
                    let mut state = self.lock();
                    state.audio = Some(branch);
                    state.update_valves();
                    Some(pad)
                }
                Err(err) => {
                    gst::error!(CAT, imp = self, "no audio branch: {err}");
                    None
                }
            },
            _ => None,
        }
    }

    fn release_pad(&self, pad: &gst::Pad) {
        self.close_all();
        let mut state = self.lock();
        let video = state
            .video
            .take_if(|b| b.pad.upcast_ref::<gst::Pad>() == pad);
        let audio = state
            .audio
            .take_if(|b| b.pad.upcast_ref::<gst::Pad>() == pad);
        if video.is_some() {
            state.encoder = None;
            state.h264 = None;
            state.jpeg = None;
        }
        if audio.is_some() {
            state.audio_config = None;
        }
        drop(state);
        if let Some(branch) = video {
            self.teardown(&branch.pad, &branch.elements);
            self.obj().notify("encoder");
        }
        if let Some(branch) = audio {
            self.teardown(&branch.pad, &branch.elements);
        }
    }

    fn change_state(
        &self,
        transition: gst::StateChange,
    ) -> Result<gst::StateChangeSuccess, gst::StateChangeError> {
        let result = self.parent_change_state(transition)?;
        if transition == gst::StateChange::ReadyToNull {
            self.close_all();
            let mut state = self.lock();
            state.h264 = None;
            state.jpeg = None;
            state.audio_config = None;
        }
        Ok(result)
    }
}

impl BinImpl for MixtapeSink {}
