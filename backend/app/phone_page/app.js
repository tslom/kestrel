// The phone door's page (app/phone.py). Plain script, no build: it is served
// as written, under a CSP that allows nothing but this origin's own files.
// Pair, list waiting cards (permission, plan, question) and answer them, write to an
// open tab, turn on notifications. Unreachable: the last cards, buttons off, nothing queued.
const TOKEN = "kestrel_token";
const LAST = "kestrel_last";
const POLL_MS = 4000;

const $ = (id) => document.getElementById(id);
const show = (el, on) => { el.hidden = !on; };
let token = localStorage.getItem(TOKEN);
let reachable = true;
let timer = null;
const answered = new Map();   // card id -> "Allowed" | "Denied" | why it failed
const drafts = new Map();     // card or tab id -> text being typed
const picks = new Map();      // card id -> { question text: Set of labels }
const sent = new Map();       // tab id -> what happened to the last message
const opened = new Set();
let face = { registered: false, since: null, until: 0 };
let facePrep = null;

const standalone = () => window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
const linked = () => new URLSearchParams(location.hash.slice(1)).get("card");
const clock = (iso) => new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

async function api(path, body, retried) {
  const headers = {};
  const sentWith = token;
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body) headers["Content-Type"] = "application/json";
  const r = await fetch(path, { method: body ? "POST" : "GET", headers, body: body && JSON.stringify(body), cache: "no-store" });
  const fresh = r.headers.get("X-Kestrel-Token");
  if (fresh && fresh !== token) { token = fresh; localStorage.setItem(TOKEN, token); }
  if (r.status === 401 && sentWith && token !== sentWith && !retried) return api(path, body, true);
  let data = null;
  try { data = await r.json(); } catch { /* a plain-text refusal from the guard */ }
  if (!r.ok) { const e = new Error(data?.detail || `refused (${r.status})`); e.status = r.status; throw e; }
  return data;
}

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}

function button(label, cls, onClick, disabled) {
  const b = el("button", cls, label);
  b.type = "button";
  b.disabled = !!disabled;
  b.addEventListener("click", onClick);
  return b;
}

function foldable(key, summary, body, cls) {
  const box = el("details", cls);
  box.open = opened.has(key);
  box.addEventListener("toggle", () => { if (box.open) opened.add(key); else opened.delete(key); });
  box.append(el("summary", null, summary), el("div", "plan-text", body));
  return box;
}

function draftBox(key, placeholder, rows = 2) {
  const t = el("textarea", "draft");
  t.rows = rows; t.placeholder = placeholder; t.maxLength = 4000;
  t.value = drafts.get(key) || "";
  t.addEventListener("input", () => drafts.set(key, t.value));
  return t;
}

// ---- pairing

async function pair(code) {
  show($("pair-error"), false);
  try {
    const got = await api("/api/pair", { code, name: /iPhone|iPad/.test(navigator.userAgent) ? "iPhone" : "Phone" });
    token = got.token;
    localStorage.setItem(TOKEN, token);
    history.replaceState(null, "", "/");
    start();
  } catch (e) {
    $("pair-error").textContent = e.status ? e.message : "Couldn't reach the Mac. Is it awake and on the tailnet?";
    show($("pair-error"), true);
  }
}

function showPairing() {
  clearInterval(timer);
  show($("cards"), false); show($("tabs"), false); show($("foot"), false); show($("pair"), true);
  show($("install-hint"), !standalone());
  $("state").textContent = "Not paired";
  $("state").className = "";
}

function unpair() {
  token = null;
  localStorage.removeItem(TOKEN);
  localStorage.removeItem(LAST);
  showPairing();
}

// ---- cards

function cardNode(c, live, canType) {
  const li = el("li", `card card-${c.kind || "permission"}${c.id === linked() ? " linked" : ""}`);
  const add = (cls, text) => { if (text) li.append(el("p", cls, text)); };
  add("card-tab", c.title);
  if (c.kind === "question") add("card-tool", "Claude is asking");
  else {
    if (c.shape) li.append(commandNode(c.shape));
    else {
      const what = el("p", "card-what", c.detail || c.tool);
      if (c.count > 1) what.textContent += ` (+${c.count - 1} more)`;
      li.append(what);
    }
    if (c.kind !== "plan" && c.detail) add("card-tool", c.shape && c.count > 1 ? `${c.tool} (+${c.count - 1} more)` : c.tool);
    if (c.shape) touchesNode(li, c.shape);
    for (const item of c.items || []) add("card-item", item);
    if (c.said) add("card-said", `Claude's words: ${c.said}`);
    if (c.explain) li.append(explainNode(c.explain, c.tool));
  }
  add("card-why", c.why);
  add("card-warn", c.warning);
  const done = answered.get(c.id);
  if (done) { add("card-done", done); return li; }
  if (live && c.answer_by && lastData?.at > c.answer_by) {
    add("card-done", "This has waited too long to answer from the phone: answer it at the desk.");
    return li;
  }
  if (c.kind === "plan") return planCard(li, c, live, canType);
  if (c.kind === "question") return questionCard(li, c, live, canType);
  return withButtons(li, c, live, "Deny", "Allow", () => ({ allow: false }));
}

const FLAG_LABELS = { network: "network", deletes: "deletes", writes_outside: "writes outside project/vault",
  sudo: "sudo", publishes: "sends or publishes" };

function commandNode(shape) {
  const pre = el("pre", "card-cmd");
  for (const line of shape.lines) {
    const row = el("span", "cmd-line");
    for (const [t, s] of line) row.append(t ? el("span", `sh-${t}`, s) : document.createTextNode(s));
    pre.append(row);
  }
  return pre;
}

function touchesNode(li, shape) {
  for (const [label, values] of [["paths", shape.paths], ["hosts", shape.hosts]]) {
    if (!values?.length) continue;
    const row = el("p", "card-touch");
    const vals = el("span", "touch-vals");
    for (const v of values) vals.append(el("code", null, v));
    row.append(el("span", "touch-label", label), vals);
    li.append(row);
  }
}

function explainNode(x, tool) {
  const what = tool === "Bash" ? "the command" : "the call";
  if (x === "pending") return el("p", "card-explain pending", `Independent explanation: reading ${what}…`);
  const box = el("div", "card-explain");
  box.append(el("p", "explain-head", `Independent explanation · a separate model saw only ${what}${x.cut ? " (cut short)" : ""}`),
    el("p", "explain-says", x.says));
  if (x.flags?.length) {
    const flags = el("p", "explain-flags");
    for (const f of x.flags) flags.append(el("span", "flag", FLAG_LABELS[f] || f));
    box.append(flags);
  }
  return box;
}

function withButtons(li, c, live, no, yes, denyBody) {
  const btns = el("div", `card-btns${c.clipped ? " one" : ""}`);
  btns.append(button(no, "", () => answer(c, denyBody(), btns), !live));
  if (c.clipped) li.append(el("p", "card-warn", "Part of this isn't shown here: allow it at the desk."));
  else btns.append(button(yes, "allow", () => answer(c, { allow: true }, btns), !live));
  li.append(btns);
  return li;
}

function planCard(li, c, live, canType) {
  if (c.plan) {
    if (c.id === linked()) opened.add(c.id);
    li.append(foldable(c.id, "Read the plan", c.plan, "plan"));
  }
  const note = canType ? draftBox(c.id, "What to change (optional, sent with Keep planning)") : null;
  if (note) li.append(note);
  return withButtons(li, c, live, "Keep planning", "Start", () => ({ allow: false, reason: note?.value || "" }));
}

function questionCard(li, c, live, canType) {
  const mine = picks.get(c.id) || new Map();
  picks.set(c.id, mine);
  const others = new Map();
  for (const q of c.questions || []) {
    const chosen = mine.get(q.question) || new Set();
    mine.set(q.question, chosen);
    const block = el("fieldset", "q");
    block.append(el("legend", "q-text", q.question));
    if (q.multiSelect) block.append(el("p", "hint", "Pick any"));
    const opts = el("div", "q-opts");
    for (const o of q.options) {
      const b = button(o.label, `q-opt${chosen.has(o.label) ? " on" : ""}`, () => {
        if (chosen.has(o.label)) chosen.delete(o.label);
        else { if (!q.multiSelect) chosen.clear(); chosen.add(o.label); }
        refreshRender();
      }, !live);
      b.setAttribute("aria-pressed", chosen.has(o.label) ? "true" : "false");
      if (o.description) b.append(el("small", null, o.description));
      opts.append(b);
    }
    block.append(opts);
    if (canType) { const t = draftBox(`${c.id}\u0000${q.question}`, "Or type your own answer", 1); others.set(q.question, t); block.append(t); }
    li.append(block);
  }
  const btns = el("div", "card-btns one");
  btns.append(button("Answer", "allow", () => {
    const answers = {};
    for (const q of c.questions || []) {
      const typed = (others.get(q.question)?.value || "").trim();
      const got = [...(mine.get(q.question) || [])];
      if (typed) got.push(typed);
      if (got.length) answers[q.question] = q.multiSelect ? got : got[got.length - 1];
    }
    answer(c, { answers }, btns);
  }, !live));
  li.append(btns);
  return li;
}

async function answer(card, body, btns) {
  btns.querySelectorAll("button").forEach((b) => { b.disabled = true; });
  try {
    const go = () => api(`/api/cards/${encodeURIComponent(card.id)}`, { ...body, seen: lastData?.at });
    await (typedIn(card, body) ? withFace(go) : go());
    answered.set(card.id, body.answers ? "Answered" : card.kind === "plan"
      ? (body.allow ? "Started" : "Sent back to planning") : body.allow ? "Allowed" : "Denied");
    drafts.delete(card.id); picks.delete(card.id);
  } catch (e) {
    if (e.status === 401) return unpair();
    // 409/410 stand (the desk won, closed, too old); the rest can be fixed and tried again.
    if ([403, 412, 422, 428, "face"].includes(e.status)) {
      alertOn(btns, e.message); btns.querySelectorAll("button").forEach((b) => { b.disabled = false; });
      return e.status === 412 ? refresh() : undefined;
    }
    answered.set(card.id, e.status ? e.message : "Not sent: the Mac can't be reached.");
  }
  refresh();
}

function alertOn(btns, text) {
  let p = btns.previousElementSibling;
  if (!p || !p.classList.contains("card-err")) { p = el("p", "card-err bad"); p.setAttribute("role", "alert"); btns.before(p); }
  p.textContent = text;
}


const b64u = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const canFace = () => !!window.PublicKeyCredential && !!navigator.credentials;
const faceOpen = () => face.until > Date.now() + 5000;
const facePurpose = () => (face.registered ? "verify" : "register");

function faceFrom(f) {
  face = { registered: !!f?.registered, since: f?.since || null, until: f?.left_s ? Date.now() + f.left_s * 1000 : 0 };
}

async function prepFace(force) {
  const purpose = facePurpose();
  if (!canFace() || (face.registered && (faceOpen() || !lastData?.can_reply))) return;
  if (!force && facePrep?.purpose === purpose && Date.now() - facePrep.at < 240000) return;
  try { facePrep = { purpose, opts: await api("/api/passkey/options", { purpose }), at: Date.now() }; }
  catch { facePrep = null; }
}

const withIds = (list) => (list || []).map((c) => ({ ...c, id: keyBytes(c.id) }));

function credJSON(c) {
  const r = c.response;
  const out = { id: c.id, rawId: b64u(c.rawId), type: c.type, clientExtensionResults: {},
    response: { clientDataJSON: b64u(r.clientDataJSON) } };
  if (c.authenticatorAttachment) out.authenticatorAttachment = c.authenticatorAttachment;
  if (r.attestationObject) Object.assign(out.response, { attestationObject: b64u(r.attestationObject),
    transports: r.getTransports ? r.getTransports() : [] });
  if (r.authenticatorData) Object.assign(out.response, { authenticatorData: b64u(r.authenticatorData),
    signature: b64u(r.signature), ...(r.userHandle ? { userHandle: b64u(r.userHandle) } : {}) });
  return out;
}

async function faceId() {
  const prep = facePrep, purpose = facePurpose();
  facePrep = null;
  const fail = (text) => Object.assign(new Error(text), { status: "face" });
  try {
    if (!canFace()) throw fail("This browser can't use Face ID here. Open Kestrel from the Home Screen.");
    if (!prep || prep.purpose !== purpose) throw fail("Face ID wasn't ready yet. Tap again in a moment.");
    const o = prep.opts;
    const cred = purpose === "register"
      ? await navigator.credentials.create({ publicKey: { ...o, challenge: keyBytes(o.challenge),
        user: { ...o.user, id: keyBytes(o.user.id) }, excludeCredentials: withIds(o.excludeCredentials) } })
      : await navigator.credentials.get({ publicKey: { ...o, challenge: keyBytes(o.challenge),
        allowCredentials: withIds(o.allowCredentials) } });
    faceFrom(await api(`/api/passkey/${purpose}`, { credential: credJSON(cred) }));
  } catch (e) {
    if (e.status === 401) throw e;
    throw e.status ? e : fail(e.name === "NotAllowedError" ? "Face ID was cancelled." : `Face ID didn't work: ${e.message}`);
  } finally {
    renderFace();
    prepFace(true);
  }
}

async function withFace(send) {
  if (face.registered && !faceOpen()) await faceId();
  try { return await send(); } catch (e) {
    if (e.status === 428) { face.until = 0; prepFace(true); e.message = "Face ID lapsed: tap again to confirm."; }
    throw e;
  }
}

function typedIn(c, body) {
  if (body.reason) return true;
  return (c.questions || []).some((q) => [body.answers?.[q.question]].flat().filter(Boolean)
    .some((v) => !q.options.some((o) => o.label === v)));
}

function renderFace() {
  const note = $("faceid-note"), btn = $("faceid-setup");
  show($("faceid"), true);
  show(btn, !face.registered && canFace());
  note.textContent = !canFace() ? "Face ID isn't available in this browser. Open Kestrel from the Home Screen to set it up."
    : !face.registered ? "Typed messages need Face ID on this phone. Allow and Deny don't."
      : faceOpen() ? `Face ID is set up. Typed messages are open until ${clock(new Date(face.until).toISOString())}.`
        : "Face ID is set up. Typed messages ask for it, then stay open for 5 minutes.";
}

async function setUpFace() {
  const btn = $("faceid-setup");
  btn.disabled = true;
  try { await faceId(); drawn = ""; refresh(); } catch (e) {
    if (e.status === 401) return unpair();
    $("faceid-note").textContent = e.message;
  } finally { btn.disabled = false; }
}

// ---- tabs (the `reply` scope)

function tabNode(t, live, canType) {
  const li = el("li", "tab");
  const head = el("div", "tab-head");
  head.append(el("span", "tab-title", t.title),
    el("span", `tab-state${t.working ? " working" : ""}`, t.working ? "working" : "idle"));
  li.append(head);
  if (t.said) li.append(foldable(`said:${t.tab}`, "What it said last", t.said, "tab-said"));
  if (t.held) li.append(el("p", "hint", `${t.held} message${t.held === 1 ? "" : "s"} waiting for this tab's turn to end`));
  if (!t.asks) { li.append(el("p", "hint", "This tab acts without asking first, so it only takes messages at the desk.")); return li; }
  if (!canType) { li.append(el("p", "hint", "Set up Face ID below to message this tab.")); return li; }
  const box = draftBox(`tab:${t.tab}`, `Message ${t.title}`);
  const note = sent.get(t.tab);
  const go = button("Send", "allow", async () => {
    const text = box.value.trim();
    if (!text) return;
    go.disabled = true;
    try {
      const r = await withFace(() => api(`/api/tabs/${encodeURIComponent(t.tab)}/reply`, { text, seen: lastData?.at }));
      sent.set(t.tab, r.held ? "Sent. It runs when the current turn ends." : "Sent.");
      drafts.delete(`tab:${t.tab}`);
    } catch (e) {
      if (e.status === 401) return unpair();
      sent.set(t.tab, e.status ? e.message : "Not sent: the Mac can't be reached.");
      if (e.status === "face" || e.status === 428 || e.status === 412) go.disabled = false;
    }
    refresh();
  }, !live);
  const row = el("div", "tab-send");
  row.append(box, go);
  li.append(row);
  if (note) li.append(el("p", "card-done", note));
  return li;
}

let lastData = null;
let lastLive = true;
let drawn = "";

// A poll that lands while you type or pick would wipe it: hold the list until you're done.
const typing = () => ["TEXTAREA", "INPUT"].includes(document.activeElement?.tagName)
  && document.activeElement.closest("#card-list, #tab-list");

function refreshRender() { if (lastData) render(lastData, lastLive, true); }

function render(data, live, force) {
  lastData = data; lastLive = live;
  $("state").className = live ? "" : "off";
  $("state").textContent = !live ? "Unreachable"
    : data.cards.length ? `${data.cards.length} waiting`
      : data.working ? `${data.working} working` : "All quiet";
  const off = $("unreachable");
  off.textContent = `Mac unreachable since ${clock(data.at)} (asleep or off the tailnet). Nothing is sent until it's back.`;
  show(off, !live);
  show($("empty"), live && data.cards.length === 0);
  const canType = !!data.can_reply && face.registered;
  const old = data.cards.filter((c) => c.answer_by && data.at > c.answer_by).map((c) => c.id);
  const shape = JSON.stringify([live, data.cards, data.tabs, data.can_answer, canType, [...answered], [...sent], old]);
  if (!force && (typing() || shape === drawn)) return;
  drawn = shape;
  $("card-list").replaceChildren(...data.cards.map((c) => cardNode(c, live && data.can_answer, canType)));
  const tabs = data.tabs || [];
  show($("tabs"), !!data.can_reply && tabs.length > 0);
  $("tab-list").replaceChildren(...tabs.map((t) => tabNode(t, live, canType)));
}

async function refresh() {
  try {
    const data = await api("/api/status");
    reachable = true;
    localStorage.setItem(LAST, JSON.stringify({ at: data.at, working: data.working,
      cards: data.cards.map(({ id, title, tool, kind }) => ({ id, title, tool, kind, detail: "" })) }));
    for (const id of answered.keys()) if (!data.cards.some((c) => c.id === id)) answered.delete(id);
    faceFrom(data.faceid);
    render(data, true);
    renderFace();
    prepFace();
  } catch (e) {
    if (e.status === 401) return unpair();
    reachable = false;
    let last = null;
    try { last = JSON.parse(localStorage.getItem(LAST)); } catch { /* nothing kept */ }
    // A status means the Mac answered (the guard's 403): reachable, but refusing us. Not "asleep".
    if (e.status) { localStorage.removeItem(LAST); $("state").textContent = e.message; $("state").className = "off"; return; }
    render(last || { cards: [], at: new Date().toISOString(), working: 0 }, false);
  }
}

// ---- notifications

const keyBytes = (b64) => Uint8Array.from(atob(b64.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));

async function notifyState() {
  const btn = $("notify"), note = $("notify-note");
  const say = (text) => { note.textContent = text; show(note, !!text); };
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    show(btn, false);
    return say(standalone() ? "This browser can't show notifications."
      : "For notifications: Share → Add to Home Screen, then open Kestrel from the Home Screen and pair there.");
  }
  if (Notification.permission === "denied") {
    show(btn, false);
    return say("Notifications are blocked for Kestrel. Allow them in Settings → Notifications → Kestrel.");
  }
  const reg = await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.getSubscription();
  show(btn, !sub);
  say(sub ? "Notifications are on: a card that waits while you're away from the Mac reaches this phone." : "");
}

async function enableNotifications() {
  const note = $("notify-note");
  try {
    if (await Notification.requestPermission() !== "granted") return notifyState();
    const reg = await navigator.serviceWorker.ready;
    const { key } = await api("/api/push/key");
    const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(key) });
    await api("/api/push/subscribe", { subscription: sub.toJSON() });
  } catch (e) {
    note.textContent = `Couldn't turn notifications on: ${e.message}`;
    show(note, true);
    return;
  }
  notifyState();
}

// ---- start

function start() {
  if (!token) return showPairing();
  show($("pair"), false); show($("cards"), true); show($("foot"), true);
  refresh();
  clearInterval(timer);
  timer = setInterval(() => { if (document.visibilityState === "visible") refresh(); }, POLL_MS);
  notifyState().catch(() => {});
}

$("pair-form").addEventListener("submit", (e) => { e.preventDefault(); pair($("pair-code").value); });
$("notify").addEventListener("click", enableNotifications);
$("forget").addEventListener("click", unpair);
$("faceid-setup").addEventListener("click", setUpFace);
document.addEventListener("visibilitychange", () => { if (token && document.visibilityState === "visible") refresh(); });
window.addEventListener("hashchange", () => { if (token) refresh(); });
window.addEventListener("online", () => { if (token && !reachable) refresh(); });

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});

// A QR from Settings carries the code in the fragment, which no server sees.
const code = new URLSearchParams(location.hash.slice(1)).get("pair");
if (code && !token) pair(code); else start();
