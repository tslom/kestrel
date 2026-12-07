// The document reader's player: one sentence is one Kokoro clip (POST /api/reader/speak), played in order with
// the next few fetched ahead, and word timings turned into events. Also its config, prefs and saved places.
// Design: DESIGN.md → Reading a document aloud.
import { fetchJSON, postJSON } from "./api.js";
import { timer } from "./timers.js";

const AHEAD = 2;
const SETTLE_MS = 150;
const CLIP_CAP = 60;

let config = null;
let asked = false;
const subs = new Set();

// For useSyncExternalStore: voices and quick actions, fetched once when something first shows them.
export function subscribeConfig(fn) {
  subs.add(fn);
  if (!asked) {
    asked = true;
    fetchJSON("/api/reader/config").then((c) => { config = c; subs.forEach((f) => f()); }, () => { asked = false; });
  }
  return () => subs.delete(fn);
}
export const configSnapshot = () => config;

const PREFS = "kestrel.reader.prefs";
const PLACES = "kestrel.reader.places";
const PLACE_CAP = 60;

function stored(key, fallback) {
  try { return JSON.parse(localStorage.getItem(key)) || fallback; } catch { return fallback; }
}
function store(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* a nicety */ }
}

export const loadPrefs = () => ({ voice: null, speed: 1, skip: true, ...stored(PREFS, {}) });
export const savePrefs = (prefs) => store(PREFS, prefs);
export const loadPlace = (docKey) => stored(PLACES, {})[docKey] || null;

// Where reading stopped in a document: its page and the sentence's opening words (indexes move with the skip setting).
export function savePlace(docKey, place) {
  const all = stored(PLACES, {});
  all[docKey] = { ...place, at: Date.now() };
  const keys = Object.keys(all).sort((a, b) => all[b].at - all[a].at);
  for (const k of keys.slice(PLACE_CAP)) delete all[k];
  store(PLACES, all);
}

function bytesOf(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

// Events: { type: "state", status, index } · { type: "word", index, word } · { type: "error", message }.
// status: idle | loading | playing | paused | saying.
export function createPlayer({ onEvent }) {
  let ctx = null;
  let node = null;
  let frame = 0;
  let gen = 0;                // bumped by anything that supersedes what is playing
  let source = { count: 0, textOf: () => "" };
  let index = -1;
  let status = "idle";
  let stale = false;          // voice or speed changed while paused: restart the sentence on resume
  let voice = null;
  let speed = 1;
  const clips = new Map();    // voice|speed|text → Promise<{ buffer, words } | null>
  const settling = timer();

  const set = (next) => { status = next; onEvent({ type: "state", status, index }); };

  async function audio() {
    if (!ctx) ctx = new AudioContext();
    if (ctx.state === "suspended") await ctx.resume();
    return ctx;
  }

  const keyOf = (text) => `${voice}|${speed}|${text}`;

  function clipFor(text) {
    const key = keyOf(text);
    if (!clips.has(key)) {
      const p = postJSON("/api/reader/speak", { text, voice, speed }).then(async (out) => (
        out ? { buffer: await ctx.decodeAudioData(bytesOf(out.audio).buffer), words: out.words } : null));
      p.catch(() => clips.delete(key));
      clips.set(key, p);
      for (const old of clips.keys()) { if (clips.size <= CLIP_CAP) break; clips.delete(old); }
    }
    return clips.get(key);
  }

  // One at a time, and only while this sentence is still the one playing: Kokoro synthesizes serially,
  // so clips nobody will hear would hold up the one a jump needs.
  function fetchAhead(i, my) {
    let k = 1;
    const next = () => {
      if (my !== gen || k > AHEAD || i + k >= source.count) return;
      clipFor(source.textOf(i + k++)).then(next, () => {});
    };
    next();
  }

  function halt() {
    cancelAnimationFrame(frame);
    if (!node) return;
    node.onended = null;
    try { node.stop(); } catch { /* already ended */ }
    node = null;
  }

  // Resolves when the clip ends; never, if something superseded it.
  function start(clip, my, onWord) {
    return new Promise((resolve) => {
      node = ctx.createBufferSource();
      node.buffer = clip.buffer;
      node.connect(ctx.destination);
      node.onended = () => { if (my === gen) resolve(); };
      const t0 = ctx.currentTime;
      node.start();
      if (!onWord || !clip.words.length) return;
      let at = -1;
      const tick = () => {
        if (my !== gen) return;
        const t = ctx.currentTime - t0;
        let w = at;
        while (w + 1 < clip.words.length && clip.words[w + 1].t0 <= t) w++;
        if (w !== at) { at = w; onWord(clip.words[w]); }
        frame = requestAnimationFrame(tick);
      };
      frame = requestAnimationFrame(tick);
    });
  }

  // `settle`: a jump by hand waits a beat, so held arrow keys or speed clicks synthesize only where they stop.
  async function play(i, settle = true) {
    const my = ++gen;
    halt();
    stale = false;
    if (i < 0 || i >= source.count) { index = -1; set("idle"); return; }
    index = i;
    set("loading");
    try {
      await audio();
      const text = source.textOf(i);
      if (settle && !clips.has(keyOf(text))) await new Promise((resolve) => { settling.start(resolve, SETTLE_MS); });
      if (my !== gen) return;
      const clip = await clipFor(text);
      if (my !== gen) return;
      if (status === "paused") { stale = true; return; }
      fetchAhead(i, my);
      if (clip) {
        set("playing");
        await start(clip, my, (word) => onEvent({ type: "word", index: i, word }));
      }
      if (my === gen) play(i + 1, false);
    } catch (e) {
      if (my !== gen) return;
      set("idle");
      onEvent({ type: "error", message: e?.message || "could not read that aloud" });
    }
  }

  function pause() {
    if (status !== "playing" && status !== "loading") return;
    ctx?.suspend();
    set("paused");
  }

  function resume() {
    if (status !== "paused") return;
    if (stale) { play(index); return; }
    ctx.resume();
    set("playing");
  }

  function stop() {
    gen++;
    halt();
    index = -1;
    set("idle");
  }

  function retune() {
    if (status === "playing" || status === "loading") play(index);
    else if (status === "paused") stale = true;
  }

  // Speak something else (a quick answer) over the reading, then pick the sentence back up.
  async function say(texts) {
    const was = status;
    const back = index;
    const my = ++gen;
    halt();
    set("saying");
    try {
      await audio();
      for (const text of texts) clipFor(text).catch(() => {});
      for (const text of texts) {
        const clip = await clipFor(text);
        if (my !== gen) return;
        if (clip) await start(clip, my, null);
      }
    } catch (e) {
      if (my !== gen) return;
      onEvent({ type: "error", message: e?.message || "could not read that aloud" });
    }
    if (was === "playing" || was === "loading") play(back);
    else if (was === "paused") { stale = true; ctx.suspend(); set("paused"); }
    else set("idle");
  }

  return {
    play: (i) => play(i), pause, resume, stop, say,
    setSource(next) { source = next; },
    setVoice(v) { if (v !== voice) { voice = v; retune(); } },
    setSpeed(s) { if (s !== speed) { speed = s; retune(); } },
    close() { gen++; halt(); ctx?.close(); ctx = null; },
  };
}
