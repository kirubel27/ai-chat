"use strict";
const $ = id => document.getElementById(id);
const thread = $("thread"), scroller = $("scroll"), text = $("text");
let id = null, chat = null, feed = null, state = null, nodes = [], drafts = {}, follow = true, askNew = true, sending = false;

function el(tag, props = {}, ...kids) {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids.filter(k => k != null));
  return e;
}
const ICONS = {
  bin: "M4 6h12M8 6V4h4v2M6 6l1 10h6l1-10", pen: "M4 16l1-4 8-8 3 3-8 8z", x: "M5 5l10 10M15 5L5 15",
};
function icon(name) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"), p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  s.setAttribute("viewBox", "0 0 20 20"); p.setAttribute("d", ICONS[name]); s.append(p); return s;
}
async function post(path, body = {}) {
  let r, d;
  const request = { method: "POST", headers: { "Content-Type": "application/json", "X-AI-Chat": "1", "X-Request": crypto.randomUUID() }, body: JSON.stringify(body) };
  for (let tries = 0; !d; tries++) {       // the browser now and then drops a request; the server does each one only once
    try { r = await fetch("/api/" + path, request); d = await r.json(); } catch {
      if (tries >= 4) throw new Error("AI Chat is not running. Close this window and open it again.");
      await new Promise(done => setTimeout(done, 100 * 2 ** tries));
    }
  }
  if (!r.ok) throw new Error(d.error || "That did not work. Try again.");
  return d;
}
const act = (path, body) => post(path, body).catch(e => tell(e.message));

// ---------- text ----------
marked.use({ gfm: true, breaks: true, renderer: { html: t => esc(t.text), image: t => esc(t.text || "picture") } });
function esc(s) { return s.replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]); }
function markdown(s) {
  const box = el("div", { className: "md" });
  box.append(DOMPurify.sanitize(marked.parse(s), { RETURN_DOM_FRAGMENT: true,
    ALLOWED_TAGS: "p br strong em del a ul ol li h1 h2 h3 h4 h5 h6 blockquote hr code pre table thead tbody tr th td".split(" "),
    ALLOWED_ATTR: ["href", "class", "start", "align"], ALLOWED_URI_REGEXP: /^https?:/i }));
  for (const a of box.querySelectorAll("a")) { a.target = "_blank"; a.rel = "noopener noreferrer"; if (a.href) a.title = a.href; }
  for (const t of box.querySelectorAll("table")) { const w = el("div", { className: "table" }); t.replaceWith(w); w.append(t); }
  for (const pre of box.querySelectorAll("pre")) {
    const code = pre.querySelector("code") || pre, raw = code.textContent, lang = (/language-([\w+#-]+)/.exec(code.className) || [])[1] || "";
    if (hljs.getLanguage(lang) && raw.length < 20000) hljs.highlightElement(code);
    const w = el("div", { className: "block" }, el("div", { className: "block-top" }, el("span", { textContent: lang || "text" }), copyButton(() => raw)));
    pre.replaceWith(w); w.append(pre);
  }
  return box;
}
function copyButton(get) {
  const b = el("button", { className: "btn quiet", type: "button", textContent: "Copy" });
  b.onclick = async () => { await navigator.clipboard.writeText(get()); b.textContent = "Copied"; setTimeout(() => b.textContent = "Copy", 1500); };
  return b;
}
// What a terminal shows: a line that rewrites itself keeps only its last version.
const screen = s => s.replace(/\r\n/g, "\n").split("\n").map(l => l.replace(/\r$/, "").split("\r").pop()).join("\n");

// ---------- one message ----------
function draw(i) {
  const it = chat.items[i], last = i === chat.items.length - 1;
  if (it.role === "user") return el("div", { className: "me", textContent: it.text });
  const box = el("div", { className: "ai" });
  if (it.think) {
    const working = last && chat.busy && !it.text && !it.calls.length, key = id + ":" + i;
    const d = el("details", { className: "think", open: thinking.has(key) }, el("summary", { textContent: working ? "Thinking now" : "What it thought" }), el("div", { textContent: it.think.trim() }));
    d.ontoggle = () => { d.open ? thinking.add(key) : thinking.delete(key); };
    box.append(d);
  }
  if (it.text) box.append(markdown(it.text));
  it.calls.forEach((c, n) => box.append(command(c, i, n)));
  if (it.note) box.append(el("p", { className: "note", textContent: it.note }));
  if (it.stopped) box.append(el("p", { className: "note", textContent: "You stopped this answer." }));
  if (it.error) {
    const e = el("div", { className: "error" }, el("span", { textContent: it.error }));
    if (last && !chat.busy) e.append(el("button", { className: "btn", textContent: "Try again", onclick: retry }));
    box.append(e);
  }
  if (last && chat.busy && !it.calls.some(c => c.status === "waiting" || c.status === "running"))
    box.append(el("div", { className: "busy" }, el("i"), el("span", { textContent: it.wait ? "Waiting" : it.text && !it.calls.length ? "Writing" : "Thinking" })));
  if (!chat.busy && it.text && !it.calls.length && (last || chat.items[i + 1].role === "user")) {
    const row = el("div", { className: "tools" }, copyButton(() => it.text));
    if (last && !it.error) row.append(el("button", { className: "btn quiet", textContent: "Answer again", onclick: retry }));
    if (it.model) row.append(el("span", { className: "by", textContent: it.model }));
    box.append(row);
  }
  return box;
}
const thinking = new Set();  // thoughts that are folded out
const grown = new Set();     // commands shown in full
function command(c, i, n) {
  if (c.tool) return el("p", { className: "kept", textContent: c.status === "invalid" || c.exit ? "Memory not changed: " + (c.output || "the request was incomplete") : (c.action === "remove" ? "Forgot: " : "Remembered: ") + c.command });
  const words = { waiting: "Waiting for you", running: "Running", denied: "Not run", stopped: "Stopped", invalid: "Not run: the command was incomplete" };
  const took = c.seconds >= 1 ? ` in ${Math.round(c.seconds)} s` : "";
  const status = c.status === "done" ? (c.exit === 0 ? "Done" + took : `Failed, code ${c.exit}`) : words[c.status];
  const card = el("div", { className: "cmd " + c.status },
    el("div", { className: "cmd-top" }, el("b", { textContent: c.reason }), el("span", { textContent: status })),
    el("pre", { className: "line", textContent: c.command }));
  const first = chat.items[i].calls.findIndex(x => x.status === "waiting") === n;
  if (c.status === "waiting" && chat.busy && first) {
    const decide = ok => e => { for (const b of e.target.parentNode.children) b.disabled = true; act(`chats/${id}/decide`, { call: c.id, ok }); };
    card.append(el("div", { className: "choose row" },
      el("button", { className: "btn main", textContent: "Run", onclick: decide(true) }),
      el("button", { className: "btn", textContent: "Don't run", onclick: decide(false) }),
      el("button", { className: "btn quiet", textContent: "Stop asking in this chat", onclick: () => setAsk(false) })));
  }
  if (c.output || c.status === "running") {
    const out = el("pre", { className: "out", textContent: screen(c.output || "") });
    out.hidden = !c.output; out.tabIndex = 0; card.append(out); card.out = out;
    if (c.status !== "running" && (c.output.length > 1500 || c.output.split("\n").length > 13)) {
      const more = el("button", { className: "more", type: "button" });
      const show = () => { const all = grown.has(c.id); out.classList.toggle("all", all); more.textContent = all ? "Show less" : "Show all"; more.setAttribute("aria-expanded", all); };
      more.onclick = () => { follow = false; grown.has(c.id) ? grown.delete(c.id) : grown.add(c.id); show(); if (!grown.has(c.id)) card.scrollIntoView({ block: "nearest" }); };
      show(); card.append(more);
    }
  }
  if (c.status === "running") {
    const input = el("input", { type: c.secret ? "password" : "text", placeholder: c.secret ? "It asks for a password. Type it here" : "Type here if it asks you something", autocomplete: "off" });
    input.setAttribute("aria-label", "Answer the running command");
    const f = el("form", { className: "type" }, input, el("button", { className: "btn", textContent: "Enter" }));
    f.onsubmit = e => { e.preventDefault(); act(`chats/${id}/input`, { text: input.value }); input.value = ""; };
    card.append(f); card.input = input;
  }
  return card;
}

// ---------- the thread ----------
function redraw(i) {
  const node = draw(i);
  if (nodes[i]) nodes[i].replaceWith(node); else thread.append(node);
  nodes[i] = node;
}
function drawAll() {
  thread.replaceChildren(); nodes = [];
  if (!chat || !chat.items.length) thread.append(emptyPage());
  else chat.items.forEach((_, i) => redraw(i));
  showBar(); stick(true);
}
function emptyPage() {
  const tries = ["How full is this computer's disk?", "What is using the most memory right now?", "Find the 10 biggest files in my Downloads"];
  return el("div", { className: "empty" }, el("h2", { textContent: "What do you need?" }),
    el("p", { textContent: "Ask a question, or ask for something to be done on this computer. You see each command and choose if it runs." }),
    el("div", { className: "tries" }, ...tries.map(t => el("button", { className: "btn", textContent: t, onclick: () => { text.value = t; grow(); text.focus(); } }))));
}
function showBar() {
  $("title").textContent = chat && chat.items.length ? chat.title : "";
  document.title = $("title").textContent ? chat.title + " - AI Chat" : "AI Chat";
  const ask = chat ? chat.ask : askNew;
  $("ask").checked = ask; $("ask-text").textContent = ask ? "Ask before running commands" : "Runs commands without asking";
  document.querySelector(".switch").classList.toggle("off", !ask);
  const busy = !!chat?.busy;
  $("stop").hidden = !busy; $("send").hidden = busy; $("send").disabled = sending || !text.value.trim();
}
function stick(now) { if (now) follow = true; if (follow) scroller.scrollTop = scroller.scrollHeight; }
scroller.addEventListener("scroll", () => { follow = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 60; $("down").hidden = follow; }, { passive: true });
new ResizeObserver(() => stick()).observe(scroller);
$("down").onclick = () => stick(true);

let dirty = new Set(), queued = false;
function later(i) {
  dirty.add(i);
  if (!queued) { queued = true; setTimeout(() => { queued = false; for (const i of dirty) if (chat?.items[i]) redraw(i); dirty.clear(); stick(); }, 60); }
}
function on(m) {
  if (m.kind === "all") { const had = chat; chat = m.chat; dirty.clear(); const f = follow; drawAll(); if (had && !f) follow = f; return; }
  if (m.kind === "item") {
    if (!chat.items.length) { thread.replaceChildren(); nodes = []; }
    const before = chat.items.length; chat.items[m.i] = m.item; dirty.delete(m.i); redraw(m.i);
    if (m.i >= before && m.i) redraw(m.i - 1);
    showBar();
  }
  if (m.kind === "think") { const it = chat.items[m.i]; it.think = (it.think || "") + m.add; later(m.i); }
  if (m.kind === "text") { chat.items[m.i].text += m.add; later(m.i); }
  if (m.kind === "out") {
    const c = chat.items[m.i].calls[m.c]; c.output = (c.output + m.add).slice(-60000);
    const card = nodes[m.i].querySelectorAll(".cmd")[m.c];
    if (card.out) { card.out.hidden = false; card.out.textContent = screen(c.output); card.out.scrollTop = card.out.scrollHeight; }
  }
  if (m.kind === "secret") { const c = chat.items[m.i].calls[m.c]; c.secret = m.on; redraw(m.i); if (m.on) nodes[m.i].querySelectorAll(".cmd")[m.c].input?.focus(); }
  if (m.kind === "busy") { chat.busy = m.on; if (chat.items.length) redraw(chat.items.length - 1); showBar(); refresh(); }
  if (m.kind === "title") { chat.title = m.title; showBar(); refresh(); }
  if (m.kind === "ask") { chat.ask = m.on; showBar(); }
  stick();
}
function open(next) {
  if (next && document.body.classList.contains("term-left")) termOpen.add(next);     // a pinned terminal stays when the chat changes
  if (feed) feed.close();
  drafts[id] = text.value; id = next; chat = null; feed = null; follow = true;
  history.replaceState(null, "", next ? "#" + next : "#"); localStorage.setItem("last", next || "");
  text.value = drafts[id] || ""; grow(); document.body.classList.remove("open"); tell("");
  if (next) {
    const f = feed = new EventSource(`/api/chats/${next}/events`);
    f.onmessage = e => { if (f === feed) on(JSON.parse(e.data)); };
    f.onerror = () => setTimeout(async () => {      // closed for good: was the chat deleted, or did only the connection end?
      if (f !== feed || f.readyState !== 2) return;
      await refresh();
      if (f === feed) open(state && !said && !state.chats.some(c => c.id === next) ? null : next);
    }, 1000);
    thread.replaceChildren(); showBar();
  } else drawAll();
  drawList(); showTerm(); if (!termOpen.has(id)) text.focus();
}

// ---------- doing things ----------
async function send() {
  const t = text.value.trim();
  if (!t || sending || chat?.busy) return;
  sending = true; showBar(); tell("");
  try {
    let to = id;
    if (!to) { to = (await post("chats")).id; if (!askNew) await post(`chats/${to}/ask`, { on: false }); }
    await post(`chats/${to}/send`, { text: t });
    text.value = ""; if (to !== id) { delete drafts[id]; open(to); askNew = true; }
    grow(); stick(true); refresh();
  } catch (e) { tell(e.message); }
  sending = false; showBar();
}
const retry = () => act(`chats/${id}/retry`);
function setAsk(on) { if (id) act(`chats/${id}/ask`, { on }); else { askNew = on; showBar(); } }
$("form").onsubmit = e => { e.preventDefault(); send(); };
$("stop").onclick = () => act(`chats/${id}/stop`);
$("new").onclick = () => { const pinned = document.body.classList.contains("term-left"); open(null); if (pinned) toggleTerm(); };
$("ask").onchange = e => setAsk(e.target.checked);
$("menu").onclick = () => document.body.classList.toggle("open");
$("shade").onclick = () => document.body.classList.remove("open");
text.onkeydown = e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } };
function grow() { text.style.height = "auto"; text.style.height = Math.min(text.scrollHeight, 220) + "px"; showBar(); }
text.oninput = grow;
let said = "";
function tell(message) { said = message; drawNotice(); }

function dialog(title, body, ok, name) {
  $("dlg-title").textContent = title; $("dlg-text").textContent = body; $("dlg-text").hidden = !body; $("dlg-ok").textContent = ok;
  const input = $("dlg-input"); input.hidden = name == null; input.value = name ?? "";
  const d = $("ask-dialog"); d.returnValue = ""; d.showModal(); if (name != null) input.select();
  return new Promise(r => d.onclose = () => r(d.returnValue === "yes" ? (name == null ? true : input.value.trim()) : null));
}
$("dlg-input").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); $("ask-dialog").close("yes"); } };

// ---------- the side ----------
function when(t) {
  const d = new Date(t * 1000), n = new Date(), days = Math.round((new Date(n).setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 864e5);
  return days === 0 ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : days === 1 ? "Yesterday" : d.toLocaleDateString([], { day: "numeric", month: "short" });
}
let listKey = "";
function drawList() {
  if (!state) return;
  const key = JSON.stringify([state.chats, id]);
  if (key === listKey) return;
  listKey = key;
  $("list").replaceChildren(...state.chats.map(c => {
    const go = el("button", { onclick: () => open(c.id) }, el("span", { textContent: c.title }),
      el("small", { className: c.waiting ? "wait" : "", textContent: c.waiting ? "Waiting for you" : c.busy ? "Working" : when(c.updated) }));
    const pen = el("button", { className: "icon", title: "Rename", onclick: async () => {
      const t = await dialog("Rename chat", "", "Rename", c.title); if (t) { await act(`chats/${c.id}/rename`, { title: t }); refresh(); } } }, icon("pen"));
    const bin = el("button", { className: "icon", title: "Delete", onclick: async () => {
      if (!await dialog("Delete this chat?", `"${c.title}" will be gone for good. Files on the computer are not touched.`, "Delete")) return;
      try { await post(`chats/${c.id}/delete`); if (c.id === id) open(null); } catch (e) { tell(e.message); } refresh(); } }, icon("bin"));
    pen.setAttribute("aria-label", "Rename " + c.title); bin.setAttribute("aria-label", "Delete " + c.title);
    return el("div", { className: "chat" + (c.id === id ? " on" : "") }, go, pen, bin);
  }));
}
$("about-btn").onclick = async () => {
  try {
    const r = await fetch("/api/about"); if (!r.ok) throw 0;
    const d = await r.json(); $("about-rules").value = d.instructions; $("about-memory").value = d.memory; $("about").was = d.memory;
    $("about-error").hidden = true; $("about").showModal();
  } catch { tell("Could not open the memory. Try again."); }
};
$("about-no").onclick = () => $("about").close();
$("about-form").onsubmit = async e => {
  e.preventDefault();
  try { await post("about", { instructions: $("about-rules").value, memory: $("about-memory").value, was: $("about").was }); $("about").close(); }
  catch (x) { $("about-error").textContent = x.message; $("about-error").hidden = false; }
};
async function pick(m, on) {
  if (on && state.gpu.state === "on") return;
  await act("gpu", { do: "on", model: m.id }); refresh();
}
async function gpu(what) {
  if (what === "off" && !await dialog("Turn the GPU off?", "The model has to load again next time, which takes about 6 minutes. The Telegram bot also stops using it.", "Turn off")) return;
  $("gpu-btn").disabled = true; await act("gpu", { do: what }); $("gpu-btn").disabled = false; refresh();
}
function drawGpu() {
  const g = state.gpu, b = $("gpu-btn"), clock = t => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  $("lamp").className = g.state;
  $("gpu-title").textContent = { on: "GPU is on", starting: "GPU is starting", off: "GPU is off", checking: "Checking the GPU" }[g.state];
  $("gpu-line").textContent = g.state === "on" ? (g.until ? `Until ${clock(g.until)} at the latest` : "") : g.state === "starting" ? g.line : "";
  $("models").hidden = g.models.length < 2;
  const box = $("models"), key = JSON.stringify([g.models, g.model, g.state]);
  if (box.key !== key) {
    box.key = key;
    box.replaceChildren(...g.models.map(m => {
      const on = m.id === g.model, b = el("button", { type: "button", disabled: g.state === "starting" || g.state === "checking", onclick: () => pick(m, on) }, el("b", { textContent: m.name }), el("span", { textContent: m.hint }));
      b.setAttribute("aria-pressed", on); return b;
    }));
  }
  b.hidden = g.state !== "on"; b.textContent = "Turn off GPU"; b.onclick = () => gpu("off");
}
let heard = "";     // a failed switch the person has read
function drawNotice() {
  const n = $("notice"), g = state?.gpu; let msg = said, btn = null;
  if (!msg && g?.state === "off") {
    if (!g.login) { msg = "Sign in to molab to use the GPU. A Chrome window opens for it."; btn = ["Sign in", "login"]; }
    else { msg = g.error ? "The GPU did not start: " + g.error : "The GPU is off. It starts by itself when you send a message, and takes about 5 minutes."; btn = [g.error ? "Try again" : "Turn on GPU", "on"]; }
  } else if (!msg && g?.state === "starting") msg = g.line + ". You can already send your message; the answer comes when it is ready.";
  else if (!msg && g?.error && g.error !== heard) { msg = "The model was not changed: " + g.error; btn = ["OK", "heard"]; }
  const key = msg + btn; if (n.key === key) return; n.key = key;
  n.hidden = !msg; n.replaceChildren(el("span", { textContent: msg }));
  if (btn) n.append(el("button", { className: "btn main", textContent: btn[0], onclick: e => { if (btn[1] === "heard") { heard = g.error; return drawNotice(); } e.target.disabled = true; gpu(btn[1]).finally(() => e.target.disabled = false); } }));
  else if (said) n.append(el("button", { className: "btn", textContent: "OK", onclick: () => tell("") }));
}
let misses = 0;
async function refresh() {
  try {
    const r = await fetch("/api/state"); if (!r.ok) throw 0;
    state = await r.json(); misses = 0; if (said.startsWith("AI Chat is not running")) said = "";
    drawList(); drawGpu(); drawNotice();
  } catch { if (++misses > 1) tell("AI Chat is not running. Close this window and open it again."); }
}
setInterval(() => document.hidden || refresh(), 4000);
document.addEventListener("visibilitychange", () => document.hidden || refresh());
// ---------- the terminals ----------
const termOpen = new Set();      // chats whose terminal panel is showing
const MONO = () => getComputedStyle(document.body).getPropertyValue("--mono");
const THEME = { background: "#10242b", foreground: "#d9e7ea", cursor: "#8fdbe3", cursorAccent: "#10242b", selectionBackground: "#3d6470",
  black: "#26414a", red: "#ff9d93", green: "#7fd6a4", yellow: "#ffc073", blue: "#8cb8ff", magenta: "#dfa8f0", cyan: "#8fdbe3", white: "#d9e7ea",
  brightBlack: "#8fabb3", brightRed: "#ffb8b0", brightGreen: "#a5e6c0", brightYellow: "#ffd6a3", brightBlue: "#b3d0ff", brightMagenta: "#eec8f8", brightCyan: "#b9ebf0", brightWhite: "#ffffff" };
const TIDS = ["a", "b"];         // at most two terminals in one chat
let panes = [], paneChat = null;

function savedPanes(cid) {
  try { const v = JSON.parse(localStorage.getItem("panes:" + cid)); if (Array.isArray(v) && v.length) return v.filter(t => TIDS.includes(t)); } catch {}
  return ["a"];
}
function rememberPanes() { if (paneChat) localStorage.setItem("panes:" + paneChat, JSON.stringify(panes.map(p => p.tid))); }

class Pane {
  constructor(tid) {
    this.tid = tid; this.keys = ""; this.sending = false; this.live = false; this.ended = false; this.feed = null;
    this.title = el("span", { className: "pane-title" });
    this.useBtn = el("button", { className: "btn", type: "button", title: "The part you selected, or the last lines", textContent: "Put in message" });
    this.closeBtn = el("button", { className: "icon pane-x", type: "button", title: "Close this terminal" }, icon("x"));
    this.closeBtn.setAttribute("aria-label", "Close this terminal");
    this.box = el("div", { className: "pane-box" });
    this.el = el("div", { className: "pane" }, el("div", { className: "pane-bar" }, this.title, this.useBtn, this.closeBtn), this.box);
    this.useBtn.onclick = () => this.put();
    this.closeBtn.onclick = () => closePane(this.tid);
    this.term = new Terminal({ fontFamily: MONO(), fontSize: 15, lineHeight: 1.2, scrollback: 5000, cursorBlink: false, theme: THEME });
    this.fit = new FitAddon.FitAddon(); this.term.loadAddon(this.fit); this.term.open(this.box);
    this.term.onData(d => {
      if (this.ended) { if (d === "\r") this.connect(); return; }
      if (!this.live) return;                      // old output being shown again must not answer for the person
      this.keys += d; this.send();
    });
    this.term.onResize(s => { if (paneChat && !this.ended) post(`chats/${paneChat}/term_size`, { t: this.tid, ...s }).catch(() => {}); });
    this.term.attachCustomKeyEventHandler(e => {
      if (e.type !== "keydown" || !e.ctrlKey || e.altKey) return true;
      const k = e.key.toLowerCase();
      if (k === "c" && (e.shiftKey || this.term.hasSelection())) { e.preventDefault(); if (this.term.hasSelection()) navigator.clipboard.writeText(this.term.getSelection()); this.term.clearSelection(); return false; }
      return k !== "v";                             // let the browser paste
    });
    this.ro = new ResizeObserver(() => $("term").hidden || this.fit.fit()); this.ro.observe(this.box);
  }
  async send() {                 // one request at a time, in order; what is typed meanwhile goes in the next one
    if (this.sending) return;
    this.sending = true; const to = paneChat;
    while (this.keys && to === paneChat) {
      const some = this.keys.slice(0, 100000); this.keys = this.keys.slice(some.length);
      try { await post(`chats/${to}/term_input`, { t: this.tid, text: some }); } catch (e) { if (!this.ended) tell(e.message); this.keys = ""; }
    }
    this.sending = false; if (this.keys) this.send();
  }
  connect() {
    this.feed?.close(); this.keys = ""; this.live = this.ended = false; this.term.reset(); this.fit.fit();
    const cid = paneChat, f = this.feed = new EventSource(`/api/chats/${cid}/term?t=${this.tid}&rows=${this.term.rows}&cols=${this.term.cols}`);
    f.onmessage = e => {
      if (f !== this.feed) return;
      const m = JSON.parse(e.data);
      if (m.end) { this.ended = true; f.close(); this.term.write("\r\n\x1b[90mThis terminal is closed. Press Enter to open a new one.\x1b[0m\r\n"); return; }
      const bytes = Uint8Array.from(atob(m.data), c => c.charCodeAt(0));
      if (m.first) { this.live = false; this.term.reset(); this.term.write(bytes, () => { if (f === this.feed) { this.live = true; post(`chats/${cid}/term_size`, { t: this.tid, rows: this.term.rows, cols: this.term.cols }).catch(() => {}); } }); }
      else this.term.write(bytes);
    };
  }
  put() {
    let t = this.term.getSelection();
    if (!t.trim()) {
      const b = this.term.buffer.active, lines = [];
      for (let y = 0; y < b.length; y++) { const l = b.getLine(y), s = l.translateToString(true); if (l.isWrapped && lines.length) lines[lines.length - 1] += s; else lines.push(s); }
      t = lines.join("\n").trimEnd().split("\n").slice(-40).join("\n");
    }
    if (!t.trim()) return;
    text.value = (text.value.trim() ? text.value.trimEnd() + "\n\n" : "") + "From my terminal:\n```\n" + t.trim() + "\n```\n";
    grow(); text.focus(); text.scrollTop = text.scrollHeight;
  }
  destroy() { this.feed?.close(); this.ro.disconnect(); this.term.dispose(); this.el.remove(); }
}

function layoutPanes() {
  const many = panes.length > 1;
  panes.forEach((p, i) => { p.closeBtn.hidden = !many; p.title.textContent = many ? `Terminal ${i + 1}` : ""; });
  $("term-split").hidden = panes.length >= TIDS.length;
  requestAnimationFrame(() => { for (const p of panes) if (!$("term").hidden) p.fit.fit(); });
}
function buildPanes() {
  for (const p of panes) p.destroy();
  panes = []; paneChat = id;
  if (!id) return;
  for (const tid of savedPanes(id)) { const p = new Pane(tid); panes.push(p); $("term-panes").append(p.el); }
  layoutPanes(); for (const p of panes) p.connect();
}
function splitTerm() {
  if (!id || panes.length >= TIDS.length) return;
  const tid = TIDS.find(t => !panes.some(p => p.tid === t));
  const p = new Pane(tid); panes.push(p); $("term-panes").append(p.el); rememberPanes(); layoutPanes(); p.connect(); p.term.focus();
}
function closePane(tid) {
  if (panes.length <= 1) return;
  const i = panes.findIndex(p => p.tid === tid); if (i < 0) return;
  panes[i].destroy(); panes.splice(i, 1); rememberPanes();
  post(`chats/${paneChat}/term_end`, { t: tid }).catch(() => {});
  layoutPanes(); panes[0]?.term.focus();
}
$("term-split").onclick = splitTerm;

function showTerm(focus) {
  const on = !!id && termOpen.has(id);
  $("term").hidden = !on; $("term-btn").setAttribute("aria-expanded", on); placeTerm();
  if (!on) { document.body.classList.remove("term-full"); $("term-full").textContent = "Full size"; for (const p of panes) p.destroy(); panes = []; paneChat = null; return; }
  if (paneChat !== id) buildPanes();
  if (focus) panes[0]?.term.focus();
}
const wide = matchMedia("(min-width: 761px)");
let pinLeft = localStorage.getItem("term-left") === "1";
function placeTerm() {           // under the chat, or on the left where the chat list was
  const left = pinLeft && wide.matches && !$("term").hidden, body = document.body.classList, main = document.querySelector("main"), had = document.activeElement;
  body.toggle("drawer", left || !wide.matches);
  if (body.contains("term-left") !== left) {
    body.toggle("term-left", left); body.remove("term-full", "open"); $("term-full").textContent = "Full size";
    left ? main.before($("term")) : main.insertBefore($("term"), document.querySelector("footer"));
    if ($("term").contains(had)) had.focus();
  }
  $("term-pin").textContent = pinLeft ? "Move down" : "Pin left";
  $("term-grip").setAttribute("aria-orientation", left ? "vertical" : "horizontal");
}
wide.onchange = placeTerm;
$("term-pin").onclick = () => { pinLeft = !pinLeft; localStorage.setItem("term-left", pinLeft ? "1" : ""); placeTerm(); layoutPanes(); panes[0]?.term.focus(); };
async function toggleTerm() {
  if (id && termOpen.has(id)) { termOpen.delete(id); showTerm(); text.focus(); return; }
  try {
    if (!id) { const to = (await post("chats")).id; if (!askNew) await post(`chats/${to}/ask`, { on: false }); const t = text.value; termOpen.add(to); open(to); askNew = true; text.value = t; grow(); }
    termOpen.add(id); showTerm(true);
  } catch (e) { tell(e.message); }
}
$("term-btn").onclick = $("term-hide").onclick = toggleTerm;
$("term-full").onclick = () => { $("term-full").textContent = document.body.classList.toggle("term-full") ? "Smaller" : "Full size"; layoutPanes(); panes[0]?.term.focus(); };
function termHeight(h) { h = Math.round(Math.max(150, Math.min(h, innerHeight * .7))); document.body.style.setProperty("--term-h", h + "px"); localStorage.setItem("term-h", h); }
function termWidth(w) { w = Math.round(Math.max(360, Math.min(w, innerWidth * .6))); document.body.style.setProperty("--term-w", w + "px"); localStorage.setItem("term-w", w); }
if (+localStorage.getItem("term-w")) termWidth(+localStorage.getItem("term-w"));
if (+localStorage.getItem("term-h")) termHeight(+localStorage.getItem("term-h"));
$("term-grip").onpointerdown = e => {
  const x = e.clientX, y = e.clientY, w = $("term").offsetWidth, h = $("term").offsetHeight, g = e.target; g.setPointerCapture(e.pointerId);
  const left = document.body.classList.contains("term-left");
  g.onpointermove = m => left ? termWidth(w + m.clientX - x) : termHeight(h + y - m.clientY); g.onpointerup = g.onpointercancel = () => g.onpointermove = null;
};
$("term-grip").onkeydown = e => { const left = document.body.classList.contains("term-left"), d = (left ? { ArrowRight: 30, ArrowLeft: -30 } : { ArrowUp: 30, ArrowDown: -30 })[e.key];
  if (d) { e.preventDefault(); left ? termWidth($("term").offsetWidth + d) : termHeight($("term").offsetHeight + d); } };
placeTerm();

// Come back to the chat that was open last time.
const back = location.hash.slice(1) || localStorage.getItem("last") || "";
refresh(); open(/^[0-9a-f]{32}$/.test(back) ? back : null);
