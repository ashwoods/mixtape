"use strict";
// The control page's Preview strip, after graph.js (its `h` and `SVG_NS`): a tile for each
// `mixtapesink` in the pipeline graph, which shows and plays what the element streams, live,
// from /api/streams/{key} (its protocol: mixtape/interfaces/http/streams.py).
//
// H.264 and Opus decode with WebCodecs, which needs a secure context (https, or localhost).
// Without it, or with `?preview=jpeg` on the page's address, a tile asks for JPEG images and
// no sound. Muted, a frame is drawn as soon as it is decoded. Unmuted, the audio plays a small
// jitter buffer behind and each frame is drawn when the audio being heard reaches its
// timestamp. `window.mixtapePreview.stats()` says how late each tile draws.

const PREVIEW = {
  jitter: 0.06,     // s of audio held before it plays, against uneven arrival
  lead: 0.3,        // s of audio queued past the jitter buffer before the clock is set again
  ahead: 1,         // s a frame may wait for the audio clock; past it, the clock is wrong
  silent: 500,      // ms without audio after which frames stop waiting for its clock
  idle: 2000,       // ms without media, while the pipeline plays, before the tile says so
  frames: 30,       // decoded frames that may wait for the audio clock
  decoding: 8,      // chunks the video decoder may queue before deltas are dropped
  retry: [1000, 2000, 5000, 10000],  // ms before watching again after the stream went
  samples: 600,     // latency samples kept for stats()
  audioOnly: 1500,  // ms of audio without a video config before a tile shows a level meter
};

/** A 16×16 icon of strokes and fills. */
function pvIcon(paths) {
  const s = document.createElementNS(SVG_NS, "svg");
  s.setAttribute("viewBox", "0 0 16 16");
  s.setAttribute("aria-hidden", "true");
  s.innerHTML = paths;
  return s;
}
const PV_ICONS = {
  muted: '<path d="M2 5.75h2.5L8 2.75v10.5L4.5 10.25H2z"/><path class="st" d="m10.5 6 4 4m0-4-4 4"/>',
  sound: '<path d="M2 5.75h2.5L8 2.75v10.5L4.5 10.25H2z"/><path class="st" d="M10.5 5.5a3.5 3.5 0 0 1 0 5m2-7a6 6 0 0 1 0 9"/>',
  full: '<path class="st" d="M2.5 6V2.5H6m4 0h3.5V6m0 4v3.5H10m-4 0H2.5V10"/>',
};

/** The median, 95th percentile and worst of `xs`, to a tenth. */
function pvSummary(xs) {
  if (!xs.length) return null;
  const a = [...xs].sort((x, y) => x - y), q = (p) => a[Math.min(a.length - 1, Math.floor(p * a.length))];
  const r = (x) => Math.round(x * 10) / 10;
  return { n: a.length, p50: r(q(0.5)), p95: r(q(0.95)), max: r(a[a.length - 1]) };
}

/** The Preview section; `reveal(key)` shows an exposed element's properties. */
function createPreview({ reveal }) {
  const forced = new URLSearchParams(location.search).get("preview") === "jpeg";
  const webcodecs = !forced && typeof VideoDecoder === "function";
  const sound = webcodecs && typeof AudioDecoder === "function" && typeof AudioContext === "function";
  const tiles = new Map();  // element key → tile
  const pipeline = { state: null, ended: false };
  let audio = null;  // the AudioContext: made on the first unmute, as browsers start none before a click

  const count = h("span", { class: "n" });
  const hint = h("span", { class: "pv-hint", text: forced ? "JPEG, without sound: ?preview=jpeg"
    : webcodecs ? "" : "JPEG, without sound: H.264 and sound need https or localhost" });
  const box = h("div", { class: "pv-tiles" });
  const section = h("section", { class: "pv-sec", "aria-label": "Preview", hidden: true },
    h("div", { class: "pv-h" }, h("h2", { class: "sec-h" }, "Preview", count), hint), box);

  /** Make a tile for each mixtapesink of the graph `g`, and drop those that went. */
  function setGraph(g) {
    const keys = Object.keys(g.nodes).filter((k) => g.nodes[k].factory === "mixtapesink");
    for (const [key, t] of tiles) if (!keys.includes(key)) { t.dispose(); tiles.delete(key); }
    let prev = null;
    for (const key of keys) {
      if (!tiles.has(key)) tiles.set(key, tile(key));
      const t = tiles.get(key);
      t.setNode(g.nodes[key]);
      // in place: moving a tile that stays would blur what has focus
      if (prev ? prev.nextElementSibling !== t.el : box.firstElementChild !== t.el) {
        prev ? prev.after(t.el) : box.prepend(t.el);
      }
      prev = t.el;
      t.wake();  // a sink removed and added back can stream again
    }
    section.hidden = !keys.length;
    count.textContent = `${keys.length} sink${keys.length === 1 ? "" : "s"}`;
  }

  /** The pipeline's state and whether it reached its end, as the page shows them. */
  function setPipeline(state, ended) {
    const playing = state === "playing" && pipeline.state !== "playing";
    pipeline.state = state;
    pipeline.ended = ended;
    for (const t of tiles.values()) {
      if (playing) t.wake();
      t.render();
    }
  }

  function tile(key) {
    const canvas = h("canvas", { width: 640, height: 360 });
    const g2d = canvas.getContext("2d");
    const msg = h("div", { class: "pv-msg" });
    const bars = h("span", { class: "pv-lv", "aria-hidden": "true" }, h("i"), h("i"), h("i"));
    const muteLabel = h("span", { class: "pv-ml", text: "Unmute" });
    const mute = h("button", { class: "pv-mute", type: "button", "aria-pressed": "false", hidden: true,
      onclick: () => setMuted(!t.muted) }, pvIcon(PV_ICONS.muted), muteLabel, bars);
    const full = h("button", { class: "pv-full", type: "button", title: "Full screen", "aria-label": "Full screen",
      onclick: () => toggleFull() }, pvIcon(PV_ICONS.full));
    const media = h("div", { class: "pv-media", ondblclick: () => toggleFull() }, canvas, msg, mute, full);
    const name = h("button", { class: "pv-name", type: "button", text: key });
    const info = h("span", { class: "pv-info" });
    const status = h("span", { class: "pv-st", role: "status" });
    const el = h("figure", { class: "pv", "data-key": key },
      h("figcaption", { class: "pv-cap" }, name, info, status), media);
    name.addEventListener("click", () => t.node && t.node.exposed && reveal(key));
    // find it in the graph: its node lights up while the tile is pointed at
    const spot = (on) => {
      for (const n of document.querySelectorAll(`#graph [data-key="${CSS.escape(key)}"]`)) n.classList.toggle("pv-spot", on);
    };
    el.addEventListener("pointerenter", () => spot(true));
    el.addEventListener("pointerleave", () => spot(false));

    const t = {
      el, node: null, muted: true,
      video: webcodecs ? "h264" : "jpeg", audio: sound,
      ws: null, open: false, phase: "connecting", reason: "", gone: false,
      config: null, media: false, picture: false, audioOnly: false,
      attempt: 0, timer: 0, disposed: false, idle: false, idleTimer: 0,
      // H.264
      vdec: null, vcodec: null, accel: "prefer-software", needKey: true, arrivals: new Map(), waiting: [], pumpTimer: 0,
      // JPEG
      jpegBusy: false, jpegNext: null,
      // Opus
      adec: null, gain: null, shift: null, lastAudio: -1e9, levels: [], firstAudio: 0,
      // stats
      frames: 0, dropped: 0, errors: 0, resyncs: 0, latency: [], av: [],
    };

    t.setNode = (node) => {
      t.node = node;
      name.disabled = !node.exposed;
      name.title = node.exposed ? `${key} · ${node.factory}\nGo to its properties` : `${key} · ${node.factory}`;
    };

    t.wake = () => {
      if (t.ws || t.disposed) return;
      clearTimeout(t.timer);
      connect();
    };

    function connect() {
      t.timer = 0;
      const scheme = location.protocol === "https:" ? "wss" : "ws";
      const url = `${scheme}://${location.host}/api/streams/${encodeURIComponent(key)}`
        + `?video=${t.video}&audio=${t.audio ? 1 : 0}`;
      const sock = new WebSocket(url);
      sock.binaryType = "arraybuffer";
      t.ws = sock;
      t.open = false;
      t.media = false;
      t.idle = false;
      clearTimeout(t.idleTimer);
      if (t.phase !== "ended") t.phase = "connecting";
      render();
      sock.onopen = () => { if (t.ws === sock) { t.open = true; idleAfter(); render(); } };
      sock.onmessage = (e) => { if (t.ws === sock) onMessage(e.data, performance.now()); };
      sock.onclose = (e) => { if (t.ws === sock) onClose(e); };
    }

    function onClose(e) {
      t.ws = null;
      t.open = false;
      stopDecoding();
      if (e.code === 1008) {
        if (t.video === "h264" && /refused the viewer/.test(e.reason)) {
          t.video = "jpeg";  // no H.264 encoder there: its warning says so; JPEG needs none
          return connect();
        }
        t.phase = "refused";
        t.reason = e.reason || "The server refused to stream it";
        render();
        return;  // until the graph or the pipeline changes
      }
      t.phase = e.code === 1001 ? "ended" : e.code === 1013 ? "behind" : "offline";
      render();
      const delay = e.code === 1013 ? 250 : PREVIEW.retry[Math.min(t.attempt++, PREVIEW.retry.length - 1)];
      t.timer = setTimeout(connect, delay);
    }

    /** Say "no frames" if nothing comes for a while: a branch that ended, or a source that
     *  stalled, sends nothing and the stream says nothing of it. */
    function idleAfter() {
      clearTimeout(t.idleTimer);
      t.idleTimer = setTimeout(() => { t.idle = true; render(); }, PREVIEW.idle);
    }

    function onMessage(buf, arrived) {
      const b = new Uint8Array(buf);
      if (b[0] === 0) return applyConfig(JSON.parse(new TextDecoder().decode(b.subarray(1))));
      if (b.length < 14) return;
      const view = new DataView(buf);
      const isKey = (b[1] & 1) === 1, ts = Number(view.getBigInt64(2)), dur = view.getUint32(10);
      const data = b.subarray(14);
      if (!t.media) {
        t.media = true;
        t.phase = "live";
        t.attempt = 0;
        t.firstAudio = arrived;
        render();
      }
      idleAfter();
      if (t.idle) { t.idle = false; render(); }
      if (b[0] === 1) t.video === "jpeg" ? onJpeg(data, arrived) : onH264(isKey, ts, dur, data, arrived);
      else if (b[0] === 2) onOpus(ts, dur, data);
    }

    // ---- config --------------------------------------------------------------------------

    function applyConfig(c) {
      t.config = c;
      const v = c.video;
      if (v && v.codec !== "jpeg" && v.codec !== t.vcodec) {
        const soft = decoderConfig(v, "prefer-software"), any = decoderConfig(v, "no-preference");
        VideoDecoder.isConfigSupported(soft).then(async (r) => {
          if (r.supported) return;
          if ((await VideoDecoder.isConfigSupported(any)).supported) {
            t.accel = "no-preference"; t.needKey = true;  // no software decoder: the platform's, late but live
            return;
          }
          if (t.video !== "h264" || t.disposed) return;
          t.video = "jpeg";  // this browser has WebCodecs but not this profile
          if (t.ws) { t.ws.onclose = null; t.ws.close(); t.ws = null; }
          stopDecoding();
          connect();
        }, () => {});
      }
      if (v) {
        el.style.setProperty("--ar", `${v.width} / ${v.height}`);
        t.audioOnly = false;
      }
      if (c.audio && !t.adec && t.audio) {
        t.adec = new AudioDecoder({ output: onAudioData, error: () => { t.errors++; t.adec = null; } });
        t.adec.configure({ codec: "opus", sampleRate: c.audio.sampleRate, numberOfChannels: c.audio.numberOfChannels });
      }
      render();
    }

    // ---- video: H.264 with WebCodecs, JPEG with createImageBitmap ---------------------------

    /** The decoder's config: software first. A hardware decoder (VideoToolbox, at least) holds
     *  back as many frames as the level allows, 8 or more, when the SPS does not say there is
     *  no reordering, and the sink's does not: ~260 ms at 30 fps, against ~1 ms in software. */
    function decoderConfig(v, accel) {
      return { codec: v.codec, codedWidth: v.width, codedHeight: v.height, optimizeForLatency: true, hardwareAcceleration: accel };
    }

    function onH264(isKey, ts, dur, data, arrived) {
      const v = t.config && t.config.video;
      if (!v || v.codec === "jpeg") return;
      if (t.vdec && t.vdec.state === "closed") t.vdec = null;
      if (t.needKey || !t.vdec || t.vcodec !== v.codec) {
        if (!isKey) { t.dropped++; return; }
        // a new decoder, or the same one for new caps: from this key frame
        t.vdec = t.vdec || new VideoDecoder({ output: onFrame, error: () => { t.errors++; t.needKey = true; } });
        try {
          t.vdec.configure(decoderConfig(v, t.accel));
        } catch { t.errors++; t.vdec = null; return; }
        t.vcodec = v.codec;
        t.needKey = false;
      }
      if (t.vdec.decodeQueueSize > PREVIEW.decoding) { t.needKey = true; t.dropped++; return; }  // behind: catch up at a key frame
      t.arrivals.set(ts, arrived);
      if (t.arrivals.size > 64) t.arrivals.delete(t.arrivals.keys().next().value);
      try {
        t.vdec.decode(new EncodedVideoChunk({ type: isKey ? "key" : "delta", timestamp: ts, duration: dur, data }));
      } catch { t.errors++; t.needKey = true; }
    }

    function onFrame(frame) {
      if (t.disposed) { frame.close(); return; }
      const arrived = t.arrivals.get(frame.timestamp);
      t.arrivals.delete(frame.timestamp);
      if (!synced()) {
        flush();
        draw(frame, arrived, null);
        return;
      }
      t.waiting.push({ frame, ts: frame.timestamp / 1e6 });
      while (t.waiting.length > PREVIEW.frames) { t.waiting.shift().frame.close(); t.dropped++; }
      pump();
    }

    function onJpeg(data, arrived) {
      if (t.jpegBusy) {
        if (t.jpegNext) t.dropped++;  // only the newest waits
        t.jpegNext = { data: data.slice(), arrived };
        return;
      }
      t.jpegBusy = true;
      createImageBitmap(new Blob([data], { type: "image/jpeg" })).then(
        (bmp) => (t.disposed ? bmp.close() : draw(bmp, arrived, null)),
        () => { t.errors++; },
      ).finally(() => {
        t.jpegBusy = false;
        const next = t.jpegNext;
        t.jpegNext = null;
        if (next && !t.disposed) onJpeg(next.data, next.arrived);
      });
    }

    /** Draw a VideoFrame or ImageBitmap and let it go. */
    function draw(img, arrived, av) {
      const w = img.displayWidth || img.width, hgt = img.displayHeight || img.height;
      if (canvas.width !== w || canvas.height !== hgt) { canvas.width = w; canvas.height = hgt; }
      g2d.drawImage(img, 0, 0, w, hgt);
      img.close();
      t.frames++;
      if (arrived != null && av == null) keep(t.latency, performance.now() - arrived);
      if (av != null) keep(t.av, av);
      if (!t.picture) { t.picture = true; render(); }
    }

    // ---- audio: Opus with WebCodecs, played through the page's AudioContext ------------------

    function onOpus(ts, dur, data) {
      if (!t.adec || t.adec.state !== "configured") return;
      if (t.adec.decodeQueueSize > 20) { t.dropped++; return; }
      try {
        t.adec.decode(new EncodedAudioChunk({ type: "key", timestamp: ts, duration: dur, data }));
      } catch { t.errors++; }
    }

    function onAudioData(d) {
      try {
        if (t.disposed) return;
        const n = d.numberOfFrames, channels = t.muted ? 1 : d.numberOfChannels;
        const planes = [];
        for (let c = 0; c < channels; c++) {
          const p = new Float32Array(n);
          d.copyTo(p, { planeIndex: c, format: "f32-planar" });
          planes.push(p);
        }
        level(planes[0]);
        t.lastAudio = performance.now();
        if (!t.muted && audio) play(planes, d.sampleRate, d.timestamp / 1e6);
      } finally {
        d.close();
      }
    }

    function play(planes, rate, ts) {
      const now = audio.currentTime;
      let when = t.shift == null ? -1 : ts + t.shift;
      if (when < now + 0.005 || when > now + PREVIEW.jitter + PREVIEW.lead) {
        // the first packet, or the buffer ran dry or grew: hold `jitter` again from here
        t.shift = now + PREVIEW.jitter - ts;
        when = ts + t.shift;
        t.resyncs++;
      }
      const buffer = audio.createBuffer(planes.length, planes[0].length, rate);
      planes.forEach((p, c) => buffer.copyToChannel(p, c));
      const src = audio.createBufferSource();
      src.buffer = buffer;
      src.connect(t.gain);
      src.start(when);
    }

    /** The stream time being heard now, in seconds. */
    function heard() {
      const o = audio.getOutputTimestamp ? audio.getOutputTimestamp() : null;
      const at = o && o.contextTime > 0
        ? o.contextTime + (performance.now() - o.performanceTime) / 1000
        : audio.currentTime - (audio.outputLatency || audio.baseLatency || 0);
      return at - t.shift;
    }

    /** Whether frames wait for the audio clock: unmuted, with audio coming. */
    const synced = () => !t.muted && audio && t.shift != null && performance.now() - t.lastAudio < PREVIEW.silent;

    /** Draw the newest frame the audio has reached; the older ones are too late to show. */
    function pump() {
      clearTimeout(t.pumpTimer);
      t.pumpTimer = 0;
      if (!t.waiting.length) return;
      if (!synced()) { flush(); return; }
      const now = heard();
      let due = -1;
      while (due + 1 < t.waiting.length && t.waiting[due + 1].ts <= now + 0.002) due++;
      if (due < 0 && t.waiting[0].ts - now > PREVIEW.ahead) due = 0;  // the clock is off: show it
      for (let i = 0; i < due; i++) { t.waiting[i].frame.close(); t.dropped++; }
      if (due >= 0) {
        const [f] = t.waiting.splice(0, due + 1).slice(-1);
        draw(f.frame, null, (now - f.ts) * 1000);
      }
      if (t.waiting.length) {
        const wait = (t.waiting[0].ts - heard()) * 1000;
        t.pumpTimer = setTimeout(pump, Math.max(1, Math.min(50, wait)));
      }
    }

    /** Draw the newest waiting frame now and drop the rest: back to drawing on decode. */
    function flush() {
      clearTimeout(t.pumpTimer);
      const last = t.waiting.pop();
      for (const f of t.waiting) { f.frame.close(); t.dropped++; }
      t.waiting = [];
      if (last) draw(last.frame, null, null);
    }

    function setMuted(muted) {
      if (muted === t.muted) return;
      if (!muted) {
        audio = audio || new AudioContext({ latencyHint: "interactive" });
        audio.resume();
        t.gain = audio.createGain();
        t.gain.connect(audio.destination);
      } else if (t.gain) {
        t.gain.disconnect();  // what is scheduled stops at once
        t.gain = null;
      }
      t.muted = muted;
      t.shift = null;
      if (muted) flush();
      render();
    }

    // ---- level: in the unmute button, or as the picture of a sink without video -------------

    let meterQueued = false;
    function level(samples) {
      let sum = 0;
      for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
      const db = 10 * Math.log10(sum / Math.max(1, samples.length) + 1e-12);
      const v = Math.max(0, Math.min(1, (db + 60) / 60));
      t.levels.push(v);
      if (t.levels.length > 120) t.levels.shift();
      if (!t.audioOnly && !(t.config && t.config.video) && performance.now() - t.firstAudio > PREVIEW.audioOnly) {
        t.audioOnly = true;  // the protocol's `video: null` is also "not yet": decide from what came
        render();
      }
      if (meterQueued) return;
      meterQueued = true;
      requestAnimationFrame(() => {
        meterQueued = false;
        const now = t.levels[t.levels.length - 1] || 0;
        [...bars.children].forEach((b, i) => { b.style.transform = `scaleY(${Math.max(0.2, Math.min(1, now * 1.6 - i * 0.25))})`; });
        if (t.audioOnly) drawLevels();
      });
    }

    function drawLevels() {
      const dpr = devicePixelRatio || 1, step = Math.round(4 * dpr);
      const w = Math.round(canvas.clientWidth * dpr) || 320, hgt = Math.round(canvas.clientHeight * dpr) || 36;
      if (canvas.width !== w || canvas.height !== hgt) { canvas.width = w; canvas.height = hgt; }
      g2d.clearRect(0, 0, w, hgt);
      g2d.fillStyle = t.muted ? "rgb(255 255 255 / .4)" : "rgb(255 255 255 / .75)";
      const n = Math.floor(w / step), from = Math.max(0, t.levels.length - n);
      t.levels.slice(from).forEach((v, i) => {
        const bh = Math.max(dpr * 2, v * hgt);
        g2d.fillRect(w - (t.levels.length - from - i) * step, (hgt - bh) / 2, step - Math.ceil(dpr), bh);
      });
      t.picture = true;
    }

    function toggleFull() {
      if (document.fullscreenElement) document.exitFullscreen();
      else if (media.requestFullscreen) media.requestFullscreen().catch(() => {});
    }

    // ---- state ---------------------------------------------------------------------------

    /** What the tile says, from its stream and the pipeline. */
    function render() {
      const p = pipeline.state, stopped = p === "null" || p === "ready";
      let state, text, note = "";
      if (t.phase === "refused") [state, text, note] = ["refused", "refused", t.reason];
      else if (stopped && !t.media) [state, text, note] = ["stopped", "stopped", "Stopped · play the pipeline to watch"];
      else if (t.phase === "ended" && !t.media) [state, text, note] = ["ended", "ended", "The stream ended"];
      else if (t.media && pipeline.ended) [state, text] = ["ended", "ended"];
      else if (t.phase === "offline" || t.phase === "behind") [state, text, note] = ["offline", "reconnecting", "Reconnecting…"];
      else if (!t.open) [state, text, note] = ["connecting", "connecting", "Connecting…"];
      else if (!t.media && t.idle && p === "playing") [state, text, note] = ["idle", "no frames",
        t.audio ? "Nothing has come from this sink yet" : "No picture from this sink yet, and no sound without WebCodecs"];
      else if (!t.media) [state, text, note] = ["connecting", "waiting", "Waiting for frames…"];
      else if (p === "paused") [state, text] = ["paused", "paused"];
      else if (t.idle) [state, text] = ["idle", "no frames"];
      else [state, text] = ["live", "live"];
      el.dataset.state = state;
      status.textContent = text;
      el.classList.toggle("dim", t.picture && state !== "live" && state !== "paused");
      el.classList.toggle("audio-only", t.audioOnly);
      msg.textContent = t.picture && state !== "refused" ? "" : note;
      msg.hidden = !msg.textContent;
      msg.classList.toggle("err", state === "refused");

      const c = t.config, v = c && c.video, a = c && c.audio;
      const parts = [];
      if (v) parts.push(`${v.width}×${v.height}`);
      if (v && (v.codec === "jpeg" || t.video === "jpeg")) parts.push("JPEG");
      if (t.audioOnly && a) parts.push(`audio · ${a.numberOfChannels === 1 ? "mono" : a.numberOfChannels === 2 ? "stereo" : `${a.numberOfChannels} ch`}`);
      info.textContent = parts.join(" · ");
      info.title = [v && v.codec, a && `${a.codec} ${a.sampleRate / 1000} kHz`].filter(Boolean).join(" · ");

      const audible = !!a && t.audio;
      mute.hidden = !audible;
      mute.setAttribute("aria-pressed", String(!t.muted));
      mute.title = t.muted ? `Unmute ${key}` : `Mute ${key}`;
      mute.setAttribute("aria-label", mute.title);
      mute.firstChild.replaceWith(pvIcon(t.muted ? PV_ICONS.muted : PV_ICONS.sound));
      muteLabel.hidden = !t.muted;
      full.hidden = t.audioOnly || !t.picture;
    }
    t.render = render;

    function stopDecoding() {
      for (const d of [t.vdec, t.adec]) if (d && d.state !== "closed") try { d.close(); } catch {}
      t.vdec = t.adec = null;
      t.vcodec = null;
      t.needKey = true;
      t.arrivals.clear();
      t.shift = null;
      flush();
      t.jpegNext = null;
    }

    t.dispose = () => {
      t.disposed = true;
      clearTimeout(t.timer);
      clearTimeout(t.idleTimer);
      if (t.ws) { t.ws.onclose = null; t.ws.close(); t.ws = null; }
      stopDecoding();
      if (t.gain) t.gain.disconnect();
      spot(false);
      el.remove();
    };

    t.stats = () => ({
      key, video: t.video, audio: t.audio && !!(t.config && t.config.audio), muted: t.muted,
      state: el.dataset.state, frames: t.frames, dropped: t.dropped, errors: t.errors, resyncs: t.resyncs,
      latency: pvSummary(t.latency),  // ms from a message's arrival to drawing it, while muted
      av: pvSummary(t.av),  // ms the frame drawn is behind the audio being heard, while unmuted
      outputLatency: audio ? Math.round(1000 * (audio.outputLatency || audio.baseLatency || 0) * 10) / 10 : null,
    });

    render();
    return t;
  }

  function keep(list, v) {
    list.push(v);
    if (list.length > PREVIEW.samples) list.shift();
  }

  const preview = { section, setGraph, setPipeline, stats: () => [...tiles.values()].map((t) => t.stats()) };
  window.mixtapePreview = { stats: preview.stats };
  return preview;
}
