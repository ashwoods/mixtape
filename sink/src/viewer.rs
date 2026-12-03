//! A viewer: one connection, with its bounded queue and its writer thread.
//!
//! The streaming threads only ever queue messages, so a slow viewer never blocks them or
//! another viewer. When a viewer's queue is full its video is dropped until the next
//! keyframe, and its oldest audio packet makes room for the newest.
use crate::protocol;
use std::collections::VecDeque;
use std::io;
use std::os::fd::{AsRawFd, RawFd};
use std::os::unix::net::UnixStream;
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::thread::JoinHandle;
use std::time::Duration;

/// Video messages a viewer may have queued: a few frames.
const VIDEO_CAP: usize = 4;
/// Audio messages a viewer may have queued: 25 Opus packets of 20 ms.
const AUDIO_CAP: usize = 25;
/// How long a blocked write waits before it looks whether the viewer was closed.
const WRITE_TIMEOUT: Duration = Duration::from_millis(100);
/// How often an idle writer looks whether the reader closed its end.
const IDLE_CHECK: Duration = Duration::from_millis(250);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum VideoWant {
    None,
    H264,
    Jpeg,
}

impl VideoWant {
    pub fn parse(s: &str) -> Option<Self> {
        match s {
            "none" => Some(Self::None),
            "h264" => Some(Self::H264),
            "jpeg" => Some(Self::Jpeg),
            _ => None,
        }
    }
}

pub type Message = Arc<Vec<u8>>;

struct Queue {
    messages: VecDeque<(u8, Message)>,
    video: usize,
    audio: usize,
    /// Drop video until a keyframe: at the start, and after a dropped frame.
    need_keyframe: bool,
    /// A keyframe was asked of the encoder for this viewer since the last one passed.
    keyframe_requested: bool,
    /// The last config queued.
    config: Option<Vec<u8>>,
    closed: bool,
}

pub struct Viewer {
    pub video: VideoWant,
    pub audio: bool,
    queue: Mutex<Queue>,
    ready: Condvar,
}

impl Viewer {
    pub fn new(video: VideoWant, audio: bool) -> Self {
        Self {
            video,
            audio,
            queue: Mutex::new(Queue {
                messages: VecDeque::new(),
                video: 0,
                audio: 0,
                need_keyframe: true,
                // The connection itself asks the encoder for a keyframe.
                keyframe_requested: true,
                config: None,
                closed: false,
            }),
            ready: Condvar::new(),
        }
    }

    fn lock(&self) -> MutexGuard<'_, Queue> {
        self.queue.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// Queues a video message, after `config` when that changed. Returns true when this
    /// viewer waits for a keyframe it has room for, and the encoder should make one.
    pub fn offer_video(&self, message: &Message, key: bool, config: &[u8]) -> bool {
        let mut q = self.lock();
        if q.closed {
            return false;
        }
        if key {
            q.keyframe_requested = false;
        }
        if q.video >= VIDEO_CAP {
            q.need_keyframe = true;
            return false;
        }
        if q.need_keyframe && !key {
            let request = !q.keyframe_requested;
            q.keyframe_requested = true;
            return request;
        }
        q.need_keyframe = false;
        q.push_config(config);
        q.messages.push_back((protocol::VIDEO, message.clone()));
        q.video += 1;
        self.ready.notify_one();
        false
    }

    /// Queues an audio message, after `config` when that changed, dropping the oldest
    /// queued audio when the queue is full.
    pub fn offer_audio(&self, message: &Message, config: &[u8]) {
        let mut q = self.lock();
        if q.closed {
            return;
        }
        if q.audio >= AUDIO_CAP {
            if let Some(i) = q.messages.iter().position(|(k, _)| *k == protocol::AUDIO) {
                q.messages.remove(i);
                q.audio -= 1;
            }
        }
        q.push_config(config);
        q.messages.push_back((protocol::AUDIO, message.clone()));
        q.audio += 1;
        self.ready.notify_one();
    }

    pub fn close(&self) {
        self.lock().closed = true;
        self.ready.notify_all();
    }

    fn is_closed(&self) -> bool {
        self.lock().closed
    }

    /// The next message to write, or None once the viewer is closed. Calls `idle` every
    /// [`IDLE_CHECK`] while there is nothing to write; it returns false to stop.
    fn next(&self, mut idle: impl FnMut() -> bool) -> Option<Message> {
        let mut q = self.lock();
        loop {
            if q.closed {
                return None;
            }
            if let Some((kind, message)) = q.messages.pop_front() {
                match kind {
                    protocol::VIDEO => q.video -= 1,
                    protocol::AUDIO => q.audio -= 1,
                    _ => {}
                }
                return Some(message);
            }
            let (guard, wait) = self
                .ready
                .wait_timeout(q, IDLE_CHECK)
                .unwrap_or_else(|e| e.into_inner());
            q = guard;
            if wait.timed_out() && q.messages.is_empty() && !q.closed {
                drop(q);
                if !idle() {
                    return None;
                }
                q = self.lock();
            }
        }
    }
}

impl Queue {
    fn push_config(&mut self, config: &[u8]) {
        if self.config.as_deref() != Some(config) {
            self.config = Some(config.to_vec());
            self.messages
                .push_back((protocol::CONFIG, Arc::new(config.to_vec())));
        }
    }
}

/// Prepares our end of a viewer's socket: writes time out, and never raise SIGPIPE.
pub fn prepare(stream: &UnixStream) -> io::Result<()> {
    stream.set_write_timeout(Some(WRITE_TIMEOUT))?;
    #[cfg(target_vendor = "apple")]
    {
        let on: libc::c_int = 1;
        // SAFETY: a valid socket and a c_int option of the right size.
        let r = unsafe {
            libc::setsockopt(
                stream.as_raw_fd(),
                libc::SOL_SOCKET,
                libc::SO_NOSIGPIPE,
                (&on as *const libc::c_int).cast(),
                size_of::<libc::c_int>() as libc::socklen_t,
            )
        };
        if r != 0 {
            return Err(io::Error::last_os_error());
        }
    }
    Ok(())
}

#[cfg(target_vendor = "apple")]
const SEND_FLAGS: libc::c_int = 0;
#[cfg(not(target_vendor = "apple"))]
const SEND_FLAGS: libc::c_int = libc::MSG_NOSIGNAL;

/// Writes all of `buf`, giving up when the viewer is closed meanwhile.
fn send_all(fd: RawFd, mut buf: &[u8], viewer: &Viewer) -> io::Result<()> {
    while !buf.is_empty() {
        // SAFETY: `buf` is valid for `buf.len()` bytes and `fd` is our open socket.
        let n = unsafe { libc::send(fd, buf.as_ptr().cast(), buf.len(), SEND_FLAGS) };
        if n < 0 {
            let err = io::Error::last_os_error();
            match err.kind() {
                io::ErrorKind::WouldBlock
                | io::ErrorKind::TimedOut
                | io::ErrorKind::Interrupted
                    if !viewer.is_closed() => {}
                _ => return Err(err),
            }
        } else {
            buf = &buf[n as usize..];
        }
    }
    Ok(())
}

/// Whether the reader closed its end. The reader never writes; whatever it sends is
/// discarded.
fn peer_closed(fd: RawFd) -> bool {
    let mut buf = [0u8; 256];
    // SAFETY: `buf` is valid for its length and `fd` is our open socket.
    let n = unsafe { libc::recv(fd, buf.as_mut_ptr().cast(), buf.len(), libc::MSG_DONTWAIT) };
    n == 0
        || (n < 0
            && !matches!(
                io::Error::last_os_error().kind(),
                io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted
            ))
}

/// Starts the viewer's writer thread. It ends when the viewer is closed, or when the
/// reader goes away, and then calls `gone`.
pub fn spawn(
    viewer: Arc<Viewer>,
    stream: UnixStream,
    name: String,
    gone: impl FnOnce() + Send + 'static,
) -> io::Result<JoinHandle<()>> {
    std::thread::Builder::new().name(name).spawn(move || {
        let fd = stream.as_raw_fd();
        while let Some(message) = viewer.next(|| !peer_closed(fd)) {
            if send_all(fd, &message, &viewer).is_err() {
                break;
            }
        }
        viewer.close();
        drop(stream);
        gone();
    })
}
