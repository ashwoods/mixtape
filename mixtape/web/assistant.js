"use strict";
// The chat with the LLM assistant (`mixtape run --http PORT --assistant MODEL`), beside the
// pipeline: a column on the right of wide windows, a sheet at the bottom of narrow ones. Loaded
// after the page's own script, whose `h` (graph.js) and `toJSON` it uses; it adds nothing to the
// page when GET /api/assistant says the server has no assistant (a null model).
//
// The protocol is the WebSocket /api/assistant/chat (mixtape/interfaces/assistant/chat.py): one
// conversation per connection. The model's text is shown as a small safe subset of Markdown
// built with DOM nodes and textContent, never as HTML.

(() => {
  const STORE = "mixtape.assistant.open";
  const WIDE = matchMedia("(min-width: 1100px)");
  const EXAMPLES = [
    "Why is a queue filling up?",
    "Which element adds the most latency?",
    "Is anything in the logs worth a look?",
  ];
  const OUTCOME = { failed: "failed", denied: "denied", interrupted: "interrupted", retried: "retried" };

  let sock = null, retry = 0, everConnected = false;
  let running = false, stopping = false;
  let turn = null;            // the turn on screen: {el, body, text, status, tools}
  const tools = new Map();    // tool call id → its row
  const asks = new Map();     // approval id → its card in the dock
  let changes = 0;

  // ---- the panel ---------------------------------------------------------------------------

  const icon = (d) => {
    const s = document.createElementNS(SVG_NS, "svg");
    s.setAttribute("viewBox", "0 0 16 16");
    s.setAttribute("aria-hidden", "true");
    s.innerHTML = d;  // a constant of this file, never model text
    return s;
  };
  const SEND = '<path d="M8 13V3.5M3.5 8 8 3.5 12.5 8" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>';
  const STOP = '<rect x="4" y="4" width="8" height="8" rx="1.5"/>';
  const UNDO = '<path d="M5.5 3.5 2.5 6.5l3 3M3 6.5h6.5a4 4 0 0 1 0 8H7" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>';

  const log = h("div", { class: "chat-log", role: "log", "aria-live": "polite", "aria-label": "Conversation" });
  const dock = h("div", { class: "chat-dock", role: "alert" });
  const input = h("textarea", { class: "in chat-in", rows: "1", placeholder: "Ask about the pipeline…",
    "aria-label": "Message the assistant", spellcheck: "true" });
  const sendBtn = h("button", { class: "chat-send", type: "button", "aria-label": "Send", title: "Send (Enter)" }, icon(SEND));
  const modelName = h("span", { class: "chat-model" });
  const newBtn = h("button", { class: "link", type: "button", text: "New chat", title: "Start a new conversation" });
  const closeBtn = h("button", { class: "x", type: "button", title: "Close", "aria-label": "Close the assistant", text: "×" });
  const undoCount = h("span", { class: "chat-undo-n" });
  const undoBtn = h("button", { class: "btn chat-undo-btn", type: "button", title: "Set back every property the assistant changed" },
    icon(UNDO), "Undo all");
  const undoBar = h("div", { class: "chat-undo", hidden: true }, undoCount, undoBtn);
  const offline = h("div", { class: "chat-offline", hidden: true, text: "Connecting to the assistant…" });
  const panel = h("aside", { class: "chat", id: "chat", "aria-label": "Assistant", hidden: true },
    h("div", { class: "chat-head" },
      h("div", { class: "chat-title" }, h("span", { class: "chat-name", text: "Assistant" }), modelName),
      newBtn, closeBtn),
    undoBar, offline, log, dock,
    h("form", { class: "chat-compose" }, input, sendBtn));

  const toggleN = h("span", { class: "n", hidden: true });
  const toggle = h("button", { class: "toggle chat-toggle", type: "button", "aria-pressed": "false",
    "aria-controls": "chat", title: "Chat with the assistant about the pipeline" }, "Assistant", toggleN);

  function setOpen(open, remember = true) {
    panel.hidden = !open;
    document.body.classList.toggle("chat-open", open);
    toggle.setAttribute("aria-pressed", String(open));
    if (remember) try { localStorage.setItem(STORE, open ? "1" : "0"); } catch {}
    updateToggle();
    if (open) scrollDown(true);
  }

  function updateToggle() {
    toggleN.hidden = !changes;
    toggleN.textContent = String(changes);
    toggleN.title = `${changes} property change${changes === 1 ? "" : "s"} to undo`;
    toggle.classList.toggle("running", running && panel.hidden);
    toggle.classList.toggle("ask", asks.size > 0);
  }

  // ---- markdown, the safe subset: paragraphs, lists, code blocks, inline code, bold ----------

  function inline(text) {
    const out = [];
    const re = /`([^`\n]+)`|\*\*([^*\n]+)\*\*/g;
    let at = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > at) out.push(text.slice(at, m.index));
      out.push(m[1] !== undefined ? h("code", { text: m[1] }) : h("strong", { text: m[2] }));
      at = re.lastIndex;
    }
    if (at < text.length) out.push(text.slice(at));
    return out;
  }

  function markdown(text) {
    const nodes = [];
    const lines = text.split("\n");
    let para = [], list = null;
    const flushPara = () => { if (para.length) nodes.push(h("p", {}, inline(para.join(" ")))); para = []; };
    const flushList = () => { if (list) nodes.push(list); list = null; };
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const fence = /^\s*```/.exec(line);
      if (fence) {
        flushPara(); flushList();
        const code = [];
        while (++i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i]);
        nodes.push(h("pre", { class: "chat-code" }, h("code", { text: code.join("\n") })));
        continue;
      }
      const item = /^\s*(?:([-*•])|(\d+)[.)])\s+(.*)$/.exec(line);
      if (item) {
        flushPara();
        const tag = item[1] ? "ul" : "ol";
        if (!list || list.tagName.toLowerCase() !== tag) { flushList(); list = h(tag); }
        list.append(h("li", {}, inline(item[3])));
        continue;
      }
      const heading = /^\s*#{1,6}\s+(.*)$/.exec(line);
      if (heading) { flushPara(); flushList(); nodes.push(h("p", {}, h("strong", {}, inline(heading[1])))); continue; }
      if (!line.trim()) { flushPara(); flushList(); continue; }
      if (list && /^\s{2,}\S/.test(line)) { list.lastChild.append(" ", ...inline(line.trim())); continue; }
      flushList();
      para.push(line.trim());
    }
    flushPara(); flushList();
    return nodes;
  }

  // ---- the transcript ----------------------------------------------------------------------

  let stick = true;  // follow the end while the reader is there
  log.addEventListener("scroll", () => { stick = log.scrollHeight - log.scrollTop - log.clientHeight < 40; });
  let scrollQueued = false;
  function scrollDown(force = false) {
    if (force) stick = true;
    if (!stick || scrollQueued) return;
    scrollQueued = true;
    requestAnimationFrame(() => { scrollQueued = false; log.scrollTop = log.scrollHeight; });
  }

  function emptyState() {
    log.replaceChildren(h("div", { class: "chat-empty" },
      h("p", { text: "Ask about the running pipeline. The assistant reads its properties, graph, measures and logs, and can try changes while you watch." }),
      h("div", { class: "chat-examples" }, EXAMPLES.map((text) =>
        h("button", { class: "chat-example", type: "button", text,
          onclick: () => { input.value = text; grow(); input.focus(); } }))),
      h("p", { class: "chat-fine", text: "Stopping, seeking or verbose logs wait for your approval. Undo sets back every property it changed." })));
  }

  function addUser(text) {
    if (log.querySelector(".chat-empty")) log.replaceChildren();
    updateCompose();
    log.append(h("div", { class: "chat-user" }, h("div", { class: "chat-bubble", text })));
  }

  function startTurn() {
    const body = h("div", { class: "chat-body" });
    const status = h("div", { class: "chat-status" }, h("span", { class: "chat-spin" }), h("span", { text: "Thinking…" }));
    const el = h("div", { class: "chat-turn" }, body, status);
    log.append(el);
    turn = { el, body, status, text: null, textEl: null };
    scrollDown(true);
  }

  function setStatus(text, kind = "busy") {
    if (!turn) return;
    turn.status.className = "chat-status " + kind;
    turn.status.replaceChildren(kind === "busy" ? h("span", { class: "chat-spin" }) : "", h("span", { text }));
  }
  function busyStatus() {
    if (stopping) setStatus("Stopping…");
    else if (asks.size) setStatus("Waiting for your approval", "busy ask");
    else setStatus("Working…");
  }

  let textQueued = false;
  function addText(delta) {
    if (!turn) startTurn();
    if (turn.textEl === null) {
      turn.text = "";
      turn.textEl = h("div", { class: "chat-text" });
      turn.body.append(turn.textEl);
    }
    turn.text += delta;
    if (textQueued) return;
    textQueued = true;
    requestAnimationFrame(() => {
      textQueued = false;
      if (turn && turn.textEl) turn.textEl.replaceChildren(...markdown(turn.text));
      scrollDown();
    });
  }
  function flushText() {
    if (turn && turn.textEl) turn.textEl.replaceChildren(...markdown(turn.text));
  }

  /** A tool call in a line: `PATCH /api/elements/q  max-size-buffers: 2`, `logs source=bus`. */
  function callLine(name, args) {
    const a = args && typeof args === "object" ? args : {};
    if (name === "api" && typeof a.path === "string") {
      const body = a.body && typeof a.body === "object" && Object.keys(a.body).length
        ? Object.entries(a.body).map(([k, v]) => `${k}: ${typeof v === "string" ? v : toJSON(v)}`).join(", ") : "";
      return [h("span", { class: "chat-verb", text: String(a.method || "") }), h("span", { class: "chat-path", text: a.path }),
        body ? h("span", { class: "chat-args", text: body }) : null];
    }
    const rest = typeof args === "string" ? args
      : Object.entries(a).map(([k, v]) => `${k}=${typeof v === "string" ? v : toJSON(v)}`).join(" ");
    return [h("span", { class: "chat-verb", text: name }), rest ? h("span", { class: "chat-args", text: rest }) : null];
  }

  function addTool(m) {
    if (!turn) startTurn();
    flushText();
    turn.textEl = null;  // text after the call is a new paragraph under it
    const state = h("span", { class: "chat-state" }, h("span", { class: "chat-spin" }));
    const result = h("pre", { class: "chat-result" });
    const el = h("details", { class: "chat-tool running" },
      h("summary", {}, h("span", { class: "chat-call" }, callLine(m.name, m.args)), state), result);
    turn.body.append(el);
    tools.set(m.id, { el, state, result });
    busyStatus();
    scrollDown();
  }

  function pretty(content) {
    try { return toJSON(JSON.parse(content), 2); } catch { return content; }
  }

  function toolResult(m) {
    const row = tools.get(m.id);
    if (!row) return;
    row.el.classList.remove("running", "asking");
    const bad = OUTCOME[m.outcome];
    row.el.classList.toggle("bad", m.outcome === "failed");
    row.el.classList.toggle("denied", m.outcome === "denied");
    row.state.replaceChildren(bad ? h("span", { class: "chat-outcome", text: bad }) : "");
    row.result.textContent = m.content ? pretty(m.content) : "(no result)";
    // a failure is worth reading at once; a success stays folded
    if (m.outcome === "failed") row.el.open = true;
    scrollDown();
  }

  function addNote(text, kind = "") {
    log.append(h("div", { class: "chat-note " + kind }, text));
    scrollDown();
  }

  // ---- approvals: in the dock above the composer, in view whatever the scroll --------------

  function ask(m) {
    const row = tools.get(m.id);
    if (row) {
      row.el.classList.add("asking");
      row.state.replaceChildren(h("span", { class: "chat-outcome", text: "needs approval" }));
    }
    const allow = h("button", { class: "btn primary", type: "button", text: "Allow" });
    const deny = h("button", { class: "btn", type: "button", text: "Deny" });
    const card = h("div", { class: "chat-ask" },
      h("div", { class: "chat-ask-h", text: "The assistant asks to run" }),
      h("div", { class: "chat-call" }, callLine(m.name, m.args)),
      m.reason ? h("div", { class: "chat-ask-why", text: m.reason }) : null,
      h("div", { class: "chat-ask-do" }, deny, allow));
    const answer = (approved) => {
      send({ type: "approve", id: m.id, approved });
      settle(m.id);
      if (row) row.state.replaceChildren(approved ? h("span", { class: "chat-spin" }) : h("span", { class: "chat-outcome", text: "denied" }));
      if (row) row.el.classList.remove("asking");
    };
    allow.addEventListener("click", () => answer(true));
    deny.addEventListener("click", () => answer(false));
    asks.set(m.id, card);
    dock.append(card);
    if (panel.hidden) setOpen(true, false);  // the run waits: show it
    busyStatus();
    updateToggle();
    scrollDown();
  }

  function settle(id) {
    const card = asks.get(id);
    if (card) card.remove();
    asks.delete(id);
    if (running) busyStatus();
    updateToggle();
  }

  // ---- a turn's end ------------------------------------------------------------------------

  function endTurn(kind, text) {
    flushText();
    for (const id of [...asks.keys()]) settle(id);
    for (const row of tools.values()) {
      if (row.el.classList.contains("running")) {
        row.el.classList.remove("running", "asking");
        row.state.replaceChildren(h("span", { class: "chat-outcome", text: "stopped" }));
      }
    }
    tools.clear();
    if (turn) {
      if (text) setStatus(text, kind);
      else turn.status.remove();
      if (!turn.body.childElementCount && kind !== "error") turn.body.remove();
    }
    turn = null;
    running = stopping = false;
    updateCompose();
    updateToggle();
    scrollDown();
  }

  const num = (n) => (n >= 10000 ? `${(n / 1000).toFixed(0)}k` : n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));

  // ---- the connection ----------------------------------------------------------------------

  function send(m) {
    if (sock && sock.readyState === WebSocket.OPEN) { sock.send(JSON.stringify(m)); return true; }
    return false;
  }

  function connect() {
    const s = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/assistant/chat`);
    sock = s;
    s.onmessage = (e) => onMessage(JSON.parse(e.data));
    s.onclose = () => {
      if (sock !== s) return;
      sock = null;
      undoBtn.classList.remove("busy");  // its `undone` will not come
      if (running) endTurn("error", "The connection was lost: this turn was stopped.");
      offline.hidden = false;
      offline.textContent = "Disconnected from the assistant · reconnecting…";
      updateCompose();
      setTimeout(connect, Math.min(5000, 400 * 2 ** retry++));
    };
  }

  function onMessage(m) {
    switch (m.type) {
      case "hello":
        retry = 0;
        modelName.textContent = m.model;
        modelName.title = m.model;
        setChanges(m.changes);
        offline.hidden = true;
        // a new connection is a new conversation on the server
        if (everConnected && log.querySelector(".chat-user")) addNote("Reconnected. The assistant starts a new conversation: it no longer has the messages above.", "rule");
        everConnected = true;
        updateCompose();
        break;
      case "text": addText(m.delta); break;
      case "tool_call": addTool(m); break;
      case "tool_result": toolResult(m); if (running) busyStatus(); break;
      case "approval": ask(m); break;
      case "done": {
        const u = m.usage || {};
        endTurn("usage", `${u.requests} request${u.requests === 1 ? "" : "s"} · ${num(u.input_tokens || 0)} tokens in, ${num(u.output_tokens || 0)} out`);
        break;
      }
      case "cancelled": {
        // the server cancels a call still running (a trial sets its properties back)
        const busy = [...tools.values()].some((row) => row.el.matches(".running:not(.asking)"));
        endTurn("stopped", busy ? "Stopped. The call that was running is cancelled." : "Stopped.");
        break;
      }
      case "error":
        // a bad message of ours does not end the turn; the model's error does
        if (running && !/^(Invalid message|A turn is running)/.test(m.detail)) endTurn("error", m.detail);
        else addNote(m.detail, "err");
        break;
      case "undone": showUndone(m.changes || []); break;
      case "changes": setChanges(m.count); break;
    }
  }

  function setChanges(n) {
    changes = n;
    undoBar.hidden = !n;
    undoCount.replaceChildren(h("b", { text: String(n) }), ` property change${n === 1 ? "" : "s"} by the assistant`);
    updateToggle();
  }

  function showUndone(list) {
    undoBtn.classList.remove("busy");
    undoBtn.disabled = false;
    if (!list.length) { addNote("Nothing to undo."); return; }
    const failed = list.filter((c) => c.error);
    addNote(h("div", {},
      h("div", { class: "chat-note-h", text: failed.length
        ? `Undid ${list.length - failed.length} of ${list.length} changes`
        : `Undid ${list.length} change${list.length === 1 ? "" : "s"}` }),
      h("ul", { class: "chat-undone" }, list.map((c) => h("li", { class: c.error ? "err" : "" },
        h("code", { text: c.path }), " → ", h("code", { text: typeof c.value === "string" ? c.value : toJSON(c.value) }),
        c.error ? h("span", { text: ` · ${c.error}` }) : null)))), failed.length ? "err" : "undo");
  }

  // ---- the composer ------------------------------------------------------------------------

  function grow() {
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight + 2, 160)}px`;
    updateCompose();
  }

  function updateCompose() {
    const live = !!sock && sock.readyState === WebSocket.OPEN;
    sendBtn.replaceChildren(icon(running ? STOP : SEND));
    sendBtn.classList.toggle("stop", running);
    sendBtn.setAttribute("aria-label", running ? "Stop" : "Send");
    sendBtn.title = running ? "Stop the assistant (Esc)" : "Send (Enter)";
    sendBtn.disabled = !live || (running ? stopping : !input.value.trim());
    newBtn.disabled = running || !live || !!log.querySelector(".chat-empty");
    undoBtn.disabled = !live || undoBtn.classList.contains("busy");
  }

  function submit() {
    if (running) { stop(); return; }
    const text = input.value.trim();
    if (!text || !send({ type: "prompt", text })) return;
    input.value = "";
    grow();
    addUser(text);
    running = true;
    startTurn();
    updateCompose();
    updateToggle();
  }

  function stop() {
    if (!running || stopping) return;
    if (send({ type: "cancel" })) { stopping = true; busyStatus(); updateCompose(); }
  }

  input.addEventListener("input", grow);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      if (!running) submit();
    }
  });
  panel.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && running) { e.preventDefault(); stop(); }
  });
  panel.querySelector("form").addEventListener("submit", (e) => { e.preventDefault(); submit(); });
  sendBtn.addEventListener("click", submit);
  newBtn.addEventListener("click", () => {
    if (running || !send({ type: "reset" })) return;
    tools.clear();
    emptyState();
    updateCompose();
    input.focus();
  });
  undoBtn.addEventListener("click", () => {
    if (send({ type: "undo" })) { undoBtn.classList.add("busy"); undoBtn.disabled = true; }
  });
  closeBtn.addEventListener("click", () => { setOpen(false); toggle.focus(); });
  toggle.addEventListener("click", () => {
    const open = panel.hidden;
    setOpen(open);
    if (open && WIDE.matches) input.focus();
  });

  // ---- start: only with an assistant ------------------------------------------------------

  fetch("/api/assistant").then((r) => (r.ok ? r.json() : null)).then((info) => {
    if (!info || !info.model) return;
    modelName.textContent = info.model;
    setChanges(info.changes);
    document.getElementById("bar-end").append(toggle);
    document.body.append(panel);
    emptyState();
    let saved = null;
    try { saved = localStorage.getItem(STORE); } catch {}
    setOpen(saved === null ? WIDE.matches : saved === "1", false);
    updateCompose();
    connect();
  }, () => {});
})();
