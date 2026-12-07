// The doc pane's reader, as state and handlers: what is being read, the selection menu, the quick answer.
// No effects: everything starts from a click or a key, and the player's events set state.
// Design: DESIGN.md → Reading a document aloud.
import { useCallback, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { postJSON } from "../lib/api";
import { draftConsole } from "../lib/turn";
import { configSnapshot, createPlayer, loadPlace, loadPrefs, savePlace, savePrefs, subscribeConfig } from "../lib/reader";
import {
  buildText, contextFor, firstOnPage, loadPages, locateSelection, rectsOf, sentenceAtPoint,
  sentenceIndexAt, sentenceRanges, spokenText,
} from "../lib/readText";

const IDLE = { status: "idle", index: -1, word: null, error: null };
const FOLLOW_PAUSE_MS = 4000;   // after the reader scrolls by hand, leave the page where they put it

// The sentence a saved place points at in this model: same page, same opening words, else the page's first.
function findPlace(model, place) {
  if (!place) return -1;
  const exact = model.sentences.findIndex((s) => s.page === place.page
    && model.text.startsWith(place.start, s.a));
  return exact >= 0 ? exact : firstOnPage(model, place.page);
}

export function useDocReader({ doc, docKey, title, currentPage, scroller, sheets }) {
  const config = useSyncExternalStore(subscribeConfig, configSnapshot);
  const [prefs, setPrefs] = useState(loadPrefs);
  const [state, setState] = useState({ key: null, ...IDLE });
  const [built, setBuilt] = useState(null);          // { key, model }
  const [menu, setMenu] = useState(null);            // { key, text, page, x, y }
  const [answer, setAnswer] = useState(null);        // { key, action, text, page, phase, answer, error }
  const [preparing, setPreparing] = useState(false);
  const box = useRef({ key: null, player: null, loaded: null, model: null, skip: null, wheel: 0, asks: 0 });

  const mine = state.key === docKey ? state : IDLE;
  const model = built?.key === docKey ? built.model : null;
  const voice = prefs.voice || config?.voice || null;

  const follow = useCallback((rects) => {
    const b = box.current;
    const el = scroller.current;
    const [page, list] = rects.entries().next().value || [];
    const sheet = sheets.current[page - 1];
    if (!el || !sheet || !list?.length || performance.now() - b.wheel < FOLLOW_PAUSE_MS) return;
    const y = sheet.offsetTop + list[0].top * sheet.offsetHeight;
    if (y < el.scrollTop + 0.1 * el.clientHeight || y > el.scrollTop + 0.72 * el.clientHeight)
      el.scrollTo({ top: y - 0.3 * el.clientHeight, behavior: "smooth" });
  }, [scroller, sheets]);

  // This document's player and page text, made on first use and dropped when the pane shows another.
  function session() {
    const b = box.current;
    if (b.key !== docKey) {
      b.player?.stop();
      Object.assign(b, { key: docKey, loaded: null, model: null, skip: null });
    }
    if (!b.player) {
      b.player = createPlayer({
        onEvent: (ev) => {
          const m = b.model;
          if (ev.type === "error") { setState((s) => ({ ...s, error: ev.message })); return; }
          if (ev.type === "word") {
            const s = m?.sentences[ev.index];
            if (s) follow(rectsOf(m, s.a + ev.word.a, s.a + ev.word.b));
            setState((prev) => (prev.index === ev.index ? { ...prev, word: ev.word } : prev));
            return;
          }
          setState({ key: b.key, status: ev.status, index: ev.index, word: null, error: null });
          const s = m?.sentences[ev.index];
          if (!s || (ev.status !== "playing" && ev.status !== "loading")) return;
          follow(rectsOf(m, s.a, s.b));
          if (ev.status === "playing") savePlace(b.key, { page: s.page, start: m.text.slice(s.a, s.a + 48) });
        },
      });
    }
    return b;
  }

  async function ensureModel(skip = prefs.skip) {
    const b = session();
    if (b.model && b.skip === skip) return b.model;
    if (!b.loaded) b.loaded = loadPages(doc);
    setPreparing(true);
    try {
      const loaded = await b.loaded;
      if (b.key !== docKey) return null;
      const m = buildText(loaded, { skip });
      Object.assign(b, { model: m, skip });
      b.player.setSource({ count: m.sentences.length, textOf: (i) => spokenText(m, m.sentences[i]) });
      setBuilt({ key: docKey, model: m });
      return m;
    } finally {
      setPreparing(false);
    }
  }

  function tune(b, next = prefs) {
    b.player.setVoice(next.voice || config?.voice || null);
    b.player.setSpeed(next.speed);
  }

  async function playFrom(pick) {
    if (!doc) return;
    const m = await ensureModel();
    if (!m) return;
    const b = session();
    tune(b);
    const i = pick(m);
    if (i >= 0) b.player.play(i);
    else setState({ key: docKey, ...IDLE, error: "No readable text here (a scan, or only skipped text)." });
  }

  function toggle() {
    const b = session();
    if (mine.status === "playing" || mine.status === "loading") b.player.pause();
    else if (mine.status === "paused") b.player.resume();
    else if (mine.status === "idle") {
      playFrom((m) => {
        const saved = findPlace(m, loadPlace(docKey));
        return saved >= 0 ? saved : firstOnPage(m, currentPage);
      });
    }
  }

  function step(by) {
    if (mine.index < 0) return;
    session().player.play(Math.max(0, mine.index + by));
  }

  function change(patch) {
    const next = { ...prefs, ...patch };
    setPrefs(next);
    savePrefs(next);
    if (box.current.key === docKey && box.current.player) tune(box.current, next);
    return next;
  }

  function setSpeed(speed) {
    const { min = 0.7, max = 2 } = config?.speed || {};
    change({ speed: Math.round(Math.min(max, Math.max(min, speed)) * 10) / 10 });
  }

  // The skip setting rebuilds the text, so the place is carried over by page and opening words.
  async function setSkip(skip) {
    change({ skip });
    const b = box.current;
    const old = b.key === docKey ? b.model : null;
    if (!old) return;
    const s = old.sentences[mine.index];
    const place = s && { page: s.page, start: old.text.slice(s.a, s.a + 48) };
    const m = await ensureModel(skip);
    if (m && place && mine.status !== "idle") b.player.play(Math.max(0, findPlace(m, place)));
  }

  function onWheel() { box.current.wheel = performance.now(); }

  // A drag selects (the menu); a plain click while reading jumps there.
  function onMouseUp(e) {
    if (e.target.closest(".rdr-pop")) return;
    const sel = window.getSelection();
    const text = sel && !sel.isCollapsed ? sel.toString().replace(/\s+/g, " ").trim() : "";
    const sheet = (text ? sel.focusNode?.parentElement : e.target)?.closest?.("[data-page]");
    if (!sheet) { setMenu(null); return; }
    const page = Number(sheet.dataset.page);
    if (text) {
      const r = sel.getRangeAt(0).getBoundingClientRect();
      const host = scroller.current.getBoundingClientRect();
      setMenu({
        key: docKey, text: text.slice(0, 2000), page,
        x: Math.min(Math.max(r.left + r.width / 2 - host.left, 110), host.width - 110),
        y: r.bottom - host.top + scroller.current.scrollTop + 6,
      });
      return;
    }
    setMenu(null);
    if (mine.status === "idle" || !model) return;
    const r = sheet.getBoundingClientRect();
    const hit = sentenceAtPoint(model, page, (e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height);
    if (hit >= 0) session().player.play(hit);
  }

  function readFromSelection() {
    const at = menu;
    setMenu(null);
    window.getSelection()?.removeAllRanges();
    if (!at) return;
    playFrom((m) => {
      const range = locateSelection(m, at.page, at.text);
      return range ? sentenceIndexAt(m, range.a) : firstOnPage(m, at.page);
    });
  }

  async function run(action, at, question) {
    const b = session();
    const seq = ++b.asks;
    const card = { key: docKey, action, text: at.text, page: at.page, question };
    setAnswer({ ...card, phase: "loading" });
    try {
      const m = await ensureModel();
      const range = m ? locateSelection(m, at.page, at.text) : null;
      const context = m ? contextFor(m, at.page, range) : {};
      const out = await postJSON("/api/reader/ask", {
        action: action.id, selection: at.text, title, page: at.page, question, ...context,
      });
      if (seq === b.asks) setAnswer({ ...card, phase: "done", answer: out.answer });
    } catch (e) {
      if (seq === b.asks) setAnswer({ ...card, phase: "error", error: e?.message || "no answer" });
    }
  }

  function act(action) {
    const at = menu;
    if (!at) return;
    setMenu(null);
    if (action.id === "ask") setAnswer({ key: docKey, action, text: at.text, page: at.page, phase: "question" });
    else run(action, at);
  }

  const card = answer?.key === docKey ? answer : null;

  function sayAnswer() {
    if (!card?.answer) return;
    const b = session();
    tune(b);
    b.player.say(sentenceRanges(card.answer).map(([a, z]) => card.answer.slice(a, z)));
  }

  function sendToChat() {
    if (!card) return;
    draftConsole(`From “${title}”, p.${card.page}: “${card.text}”\n\n`);
    setAnswer(null);
  }

  // Keys for the pane: true when one was handled.
  function onKey(e) {
    if (e.metaKey || e.ctrlKey || e.altKey || /^(INPUT|TEXTAREA|SELECT|BUTTON)$/.test(e.target.tagName)) return false;
    const openMenu = menu?.key === docKey ? menu : null;
    if (e.key === "Escape" && (openMenu || card)) { setMenu(null); setAnswer(null); return true; }
    const action = openMenu && config?.actions.find((a) => a.key === e.key.toLowerCase());
    if (action) { act(action); return true; }
    if (e.key === " ") { toggle(); return true; }
    if (e.key === "ArrowLeft" && mine.index >= 0) { step(-1); return true; }
    if (e.key === "ArrowRight" && mine.index >= 0) { step(1); return true; }
    if (e.key === "[") { setSpeed(prefs.speed - 0.1); return true; }
    if (e.key === "]") { setSpeed(prefs.speed + 0.1); return true; }
    return false;
  }

  // Unmounting the bar (the pane closed, or shows another document) stops the voice.
  const mounted = useCallback((el) => { if (!el) box.current.player?.stop(); }, []);

  const sentence = model && mine.index >= 0 ? model.sentences[mine.index] : null;
  const marks = useMemo(
    () => (sentence ? rectsOf(model, sentence.a, sentence.b) : null), [model, sentence]);
  const wordMarks = useMemo(
    () => (sentence && mine.word ? rectsOf(model, sentence.a + mine.word.a, sentence.a + mine.word.b) : null),
    [model, sentence, mine.word]);

  return {
    config, prefs, voice, preparing, marks, wordMarks, mounted,
    status: mine.status, error: mine.error, page: sentence?.page || null,
    resumePage: mine.status === "idle" && doc ? loadPlace(docKey)?.page || null : null,
    menu: menu?.key === docKey ? menu : null, card,
    toggle, step, setSpeed, setSkip, setVoice: (v) => change({ voice: v }),
    onWheel, onMouseUp, onKey, act, readFromSelection, sayAnswer, sendToChat,
    ask: (question) => card && run(card.action, card, question),
    closeCard: () => setAnswer(null),
  };
}
