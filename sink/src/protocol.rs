//! Wire protocol v1: the messages a viewer's socket carries.
//!
//! Each message is a u32 big-endian length, then the message. Byte 0 of a message is its
//! kind: [`CONFIG`], [`VIDEO`] or [`AUDIO`]. A config is JSON; a media message is a flags
//! byte, an i64 BE running time in µs, a u32 BE duration in µs and the payload.

pub const CONFIG: u8 = 0;
pub const VIDEO: u8 = 1;
pub const AUDIO: u8 = 2;

/// Flags bit 0: the payload decodes on its own (an H.264 IDR, a JPEG, an Opus packet).
pub const FLAG_KEY: u8 = 1;

/// Opus is always encoded at this rate.
pub const SAMPLE_RATE: u32 = 48_000;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct VideoConfig {
    /// `avc1.PPCCLL` or `jpeg`.
    pub codec: String,
    pub width: i32,
    pub height: i32,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct AudioConfig {
    pub channels: i32,
}

/// A framed config message.
pub fn config(video: Option<&VideoConfig>, audio: Option<&AudioConfig>) -> Vec<u8> {
    let video = match video {
        Some(v) => format!(
            r#"{{"codec":"{}","width":{},"height":{}}}"#,
            v.codec, v.width, v.height
        ),
        None => "null".into(),
    };
    let audio = match audio {
        Some(a) => format!(
            r#"{{"codec":"opus","sampleRate":{SAMPLE_RATE},"numberOfChannels":{}}}"#,
            a.channels
        ),
        None => "null".into(),
    };
    let json = format!(r#"{{"protocol":1,"video":{video},"audio":{audio}}}"#);
    let mut out = Vec::with_capacity(5 + json.len());
    out.extend_from_slice(&(1 + json.len() as u32).to_be_bytes());
    out.push(CONFIG);
    out.extend_from_slice(json.as_bytes());
    out
}

/// A framed media message.
pub fn media(kind: u8, key: bool, timestamp_us: i64, duration_us: u32, payload: &[u8]) -> Vec<u8> {
    let len = 14 + payload.len();
    let mut out = Vec::with_capacity(4 + len);
    out.extend_from_slice(&(len as u32).to_be_bytes());
    out.push(kind);
    out.push(if key { FLAG_KEY } else { 0 });
    out.extend_from_slice(&timestamp_us.to_be_bytes());
    out.extend_from_slice(&duration_us.to_be_bytes());
    out.extend_from_slice(payload);
    out
}

/// The NAL units of an Annex B byte stream, without their start codes.
fn nal_units(data: &[u8]) -> impl Iterator<Item = &[u8]> {
    let mut starts = Vec::new();
    let mut i = 0;
    while i + 3 <= data.len() {
        if data[i] == 0 && data[i + 1] == 0 && data[i + 2] == 1 {
            starts.push(i + 3);
            i += 3;
        } else {
            i += 1;
        }
    }
    let ends: Vec<usize> = starts
        .iter()
        .skip(1)
        .map(|&s| {
            // The next start code, without its leading zero for a 4-byte one.
            let mut e = s - 3;
            if e > 0 && data[e - 1] == 0 {
                e -= 1;
            }
            e
        })
        .chain(std::iter::once(data.len()))
        .collect();
    starts
        .into_iter()
        .zip(ends)
        .map(move |(s, e)| &data[s..e.max(s)])
}

/// The WebCodecs codec string (`avc1.PPCCLL`) of the first SPS in an Annex B access unit.
pub fn h264_codec(au: &[u8]) -> Option<String> {
    nal_units(au)
        .find(|nal| nal.first().is_some_and(|h| h & 0x1f == 7) && nal.len() >= 4)
        .map(|sps| format!("avc1.{:02x}{:02x}{:02x}", sps[1], sps[2], sps[3]))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn codec_from_sps() {
        let au = [
            0, 0, 0, 1, 0x09, 0xf0, // AUD
            0, 0, 0, 1, 0x67, 0x42, 0xc0, 0x1f, 0xda, // SPS
            0, 0, 1, 0x68, 0xce, // PPS
            0, 0, 1, 0x65, 0x88, // IDR
        ];
        assert_eq!(h264_codec(&au).as_deref(), Some("avc1.42c01f"));
        assert_eq!(h264_codec(&[0, 0, 1, 0x41, 0x9a]), None);
    }

    #[test]
    fn config_json() {
        let v = VideoConfig {
            codec: "avc1.64001f".into(),
            width: 640,
            height: 360,
        };
        let msg = config(Some(&v), None);
        assert_eq!(
            u32::from_be_bytes(msg[..4].try_into().unwrap()) as usize,
            msg.len() - 4
        );
        assert_eq!(msg[4], CONFIG);
        assert_eq!(
            std::str::from_utf8(&msg[5..]).unwrap(),
            r#"{"protocol":1,"video":{"codec":"avc1.64001f","width":640,"height":360},"audio":null}"#
        );
        let msg = config(None, Some(&AudioConfig { channels: 2 }));
        assert_eq!(
            std::str::from_utf8(&msg[5..]).unwrap(),
            r#"{"protocol":1,"video":null,"audio":{"codec":"opus","sampleRate":48000,"numberOfChannels":2}}"#
        );
    }

    #[test]
    fn media_header() {
        let msg = media(VIDEO, true, -5, 33_333, b"xy");
        assert_eq!(&msg[..4], &16u32.to_be_bytes());
        assert_eq!(msg[4], VIDEO);
        assert_eq!(msg[5], FLAG_KEY);
        assert_eq!(&msg[6..14], &(-5i64).to_be_bytes());
        assert_eq!(&msg[14..18], &33_333u32.to_be_bytes());
        assert_eq!(&msg[18..], b"xy");
    }
}
