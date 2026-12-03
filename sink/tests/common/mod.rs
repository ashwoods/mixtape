//! Helpers for the integration tests: real pipelines and a reader on a viewer's socket.
#![allow(dead_code)]

use gst::prelude::*;
use std::io::Read;
use std::os::fd::FromRawFd;
use std::os::unix::net::UnixStream;
use std::sync::Once;
use std::time::{Duration, Instant};

pub const CONFIG: u8 = 0;
pub const VIDEO: u8 = 1;
pub const AUDIO: u8 = 2;

pub fn init() {
    static INIT: Once = Once::new();
    INIT.call_once(|| {
        gst::init().expect("GStreamer initializes");
        gstmixtape::plugin_register_static().expect("the plugin registers");
    });
}

/// A pipeline, set to NULL when dropped.
pub struct Pipeline {
    pub pipeline: gst::Pipeline,
}

impl Pipeline {
    pub fn launch(description: &str) -> Self {
        init();
        let pipeline = gst::parse::launch(description)
            .unwrap_or_else(|e| panic!("{description}: {e}"))
            .downcast::<gst::Pipeline>()
            .expect("a pipeline");
        Self { pipeline }
    }

    pub fn sink(&self) -> gst::Element {
        self.pipeline.by_name("s").expect("an element named s")
    }

    pub fn child(&self, name: &str) -> Option<gst::Element> {
        self.sink()
            .downcast::<gst::Bin>()
            .expect("a bin")
            .by_name(name)
    }

    pub fn play(&self) {
        self.pipeline
            .set_state(gst::State::Playing)
            .expect("the pipeline starts");
        let (result, state, _) = self.pipeline.state(gst::ClockTime::from_seconds(10));
        result.expect("the pipeline reaches its state");
        assert_eq!(state, gst::State::Playing);
    }

    pub fn viewers(&self) -> i32 {
        self.sink().property("viewers")
    }

    pub fn connect(&self, video: &str, audio: bool) -> Reader {
        let fd = self.try_connect(video, audio);
        assert!(fd >= 0, "connect({video}, {audio}) failed");
        // SAFETY: connect hands us the fd, which nothing else owns.
        let stream = unsafe { UnixStream::from_raw_fd(fd) };
        stream
            .set_read_timeout(Some(Duration::from_secs(10)))
            .expect("a read timeout");
        Reader { stream }
    }

    pub fn try_connect(&self, video: &str, audio: bool) -> i32 {
        self.sink()
            .emit_by_name::<i32>("connect", &[&video, &audio])
    }

    /// Counts the buffers that reach the sink pad of the bin's child `name`.
    pub fn count_buffers(&self, name: &str) -> std::sync::Arc<std::sync::atomic::AtomicUsize> {
        let count = std::sync::Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let counter = count.clone();
        self.child(name)
            .unwrap_or_else(|| panic!("no {name}"))
            .static_pad("sink")
            .expect("a sink pad")
            .add_probe(gst::PadProbeType::BUFFER, move |_, _| {
                counter.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                gst::PadProbeReturn::Ok
            });
        count
    }
}

impl Drop for Pipeline {
    fn drop(&mut self) {
        let _ = self.pipeline.set_state(gst::State::Null);
    }
}

#[derive(Debug)]
pub struct Message {
    pub kind: u8,
    pub key: bool,
    pub timestamp: i64,
    pub duration: u32,
    pub payload: Vec<u8>,
}

impl Message {
    pub fn json(&self) -> serde_json::Value {
        assert_eq!(self.kind, CONFIG);
        serde_json::from_slice(&self.payload).expect("config is JSON")
    }
}

/// The caller's end of a viewer's socket.
pub struct Reader {
    pub stream: UnixStream,
}

impl Reader {
    /// The next message, or None at EOF. Panics after 10 s without one.
    pub fn next(&mut self) -> Option<Message> {
        let mut len = [0u8; 4];
        match self.stream.read_exact(&mut len) {
            Ok(()) => {}
            Err(e) if e.kind() == std::io::ErrorKind::UnexpectedEof => return None,
            Err(e) => panic!("reading a message: {e}"),
        }
        let mut body = vec![0u8; u32::from_be_bytes(len) as usize];
        match self.stream.read_exact(&mut body) {
            Ok(()) => {}
            // A viewer ended while a write to it was stuck: its last message is cut short.
            Err(e) if e.kind() == std::io::ErrorKind::UnexpectedEof => return None,
            Err(e) => panic!("reading a message: {e}"),
        }
        let kind = body[0];
        if kind == CONFIG {
            return Some(Message {
                kind,
                key: false,
                timestamp: 0,
                duration: 0,
                payload: body[1..].to_vec(),
            });
        }
        assert!(body.len() >= 14, "a media message has a header");
        Some(Message {
            kind,
            key: body[1] & 1 == 1,
            timestamp: i64::from_be_bytes(body[2..10].try_into().unwrap()),
            duration: u32::from_be_bytes(body[10..14].try_into().unwrap()),
            payload: body[14..].to_vec(),
        })
    }

    /// Messages until `done` says enough, or `limit` passes.
    pub fn read_until(
        &mut self,
        limit: Duration,
        mut done: impl FnMut(&[Message]) -> bool,
    ) -> Vec<Message> {
        let start = Instant::now();
        let mut messages = Vec::new();
        while start.elapsed() < limit && !done(&messages) {
            match self.next() {
                Some(m) => messages.push(m),
                None => break,
            }
        }
        messages
    }
}

/// The NAL unit types of an Annex B access unit, in order.
pub fn nal_types(au: &[u8]) -> Vec<u8> {
    let mut types = Vec::new();
    let mut i = 0;
    while i + 3 < au.len() {
        if au[i] == 0 && au[i + 1] == 0 && au[i + 2] == 1 {
            types.push(au[i + 3] & 0x1f);
            i += 3;
        } else {
            i += 1;
        }
    }
    types
}

/// Waits up to `limit` for `f` to hold.
pub fn eventually(limit: Duration, mut f: impl FnMut() -> bool) -> bool {
    let start = Instant::now();
    while start.elapsed() < limit {
        if f() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    f()
}
