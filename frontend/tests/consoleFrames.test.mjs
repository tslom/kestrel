// lib/consoleFrames.js and lib/interrupted.js under node: the socket's frames and resuming a cut-off tab.
// backend/tests/test_console_work.py runs it.
import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";

const store = new Map();
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
};
const { handleFrame, limitAfter, logAfter, resultText, withShell } = await import("../src/lib/consoleFrames.js");
const { LIMIT_RESUME_TEXT, cutLine, cutOff, cutWhy, interruptedRows, resumeText } = await import("../src/lib/interrupted.js");
const { readAuto, writeAuto } = await import("../src/lib/autoResume.js");

beforeEach(() => store.clear());

// A console's context: state the setters keep, plus every call made, by name.
function rig(over = {}) {
  const s = { entries: [], busy: false, limited: undefined, sent: [], emitted: [], calls: [] };
  const ref = (v) => ({ current: v });
  const setter = (key) => (v) => { s[key] = typeof v === "function" ? v(s[key]) : v; };
  const noop = (name) => (...a) => s.calls.push([name, ...a]);
  const c = new Proxy({
    tabId: "t1", profile: "general", sessionKey: "console_session:t1", rewindAtKey: "console_rewind:t1",
    ws: { send: (x) => s.sent.push(JSON.parse(x)) },
    announcedRef: ref(null), liveModelRef: ref(null), retryTextRef: ref(null), sendTextRef: ref(null),
    onOpenTabRef: ref(null), onTabsRef: ref(null), onMessageTabRef: ref(null), activeRef: ref(true),
    busyRef: ref(false), queuedRef: ref([]), unqueuedRef: ref(() => {}), voiceOutRef: ref(false),
    prLinkDueRef: ref(null), mergeCallRef: ref(null), onTabSetRef: ref(null), diffReloadRef: ref(null),
    reportsRef: ref([]), prNotesRef: ref([]), prwRef: ref({ watching: false }), thenConversationRef: ref(null),
    rewindConversationRef: ref(null), quietResumeRef: ref(false),
    bufferText: (t) => setter("entries")((p) => [...p, { kind: "text", text: t }]),
    emit: (ev) => s.emitted.push(ev),
    markLimited: (v) => { s.limited = v; },
    setEntries: setter("entries"), setBusy: setter("busy"), setWakeDue: setter("wakeDue"),
    ...over,
  }, { get: (t, k) => (k in t ? t[k] : (t[k] = noop(k))) });
  return { s, c, send: (...frames) => frames.forEach((f) => handleFrame(f, c)) };
}

test("a turn renders: the user's message, a reply, a tool call and its result, the footer", () => {
  const { s, send } = rig();
  send({ type: "replay_user", text: "list my notes" },
       { type: "text_delta", text: "Looking." },
       { type: "tool_use", id: "u1", name: "Read", detail: "notes.md" },
       { type: "tool_result", id: "u1", text: "3 notes" },
       { type: "result", duration_ms: 4200, tokens_in: 12_000, tokens_out: 800 });
  assert.deepEqual(s.entries.map((e) => e.kind), ["user", "text", "tool", "result"]);
  assert.equal(s.entries[2].result, "3 notes");
  assert.equal(s.entries[3].text, "done · 4.2s · 12.0k in · 800 out");
  assert.equal(s.busy, false);
  assert.deepEqual(s.emitted.map((e) => e.type), ["start", "call", "done", "end"]);
});

test("a subagent's call is marked, and the question card has no raw chip", () => {
  assert.equal(logAfter([], { type: "tool_use", name: "Read", parent: "a1" })[0].name, "↳Read");
  assert.deepEqual(logAfter([], { type: "tool_use", name: "AskUserQuestion" }), []);
});

test("a resumed session's own status line is quiet unless it warns", () => {
  const { s, c, send } = rig();
  c.quietResumeRef.current = true;
  send({ type: "status", text: "Resumed session abc" });
  assert.equal(s.entries.length, 0);
  send({ type: "status", text: "Resumed session abc" });   // the quiet is spent
  assert.equal(s.entries.length, 1);
});

test("the shell block follows its pty, output and end", () => {
  let log = [{ kind: "shell", output: "" }];
  log = withShell(log, { type: "shell_tty", id: 7 });
  log = withShell(log, { type: "shell_output", text: "hi" });
  log = withShell(log, { type: "shell_done", code: 0 });
  assert.deepEqual(log[0], { kind: "shell", output: "hi", ttyId: 7, code: 0, background: false });
  assert.equal(withShell([], { type: "shell_tty", id: 1 }).length, 0);
});

// Cut off by the usage limit: the mark survives an error turn, and only a clean turn clears it.
test("a turn the usage limit cut off marks the tab; an error leaves the mark; a clean turn clears it", () => {
  const { s, send } = rig();
  send({ type: "result", is_error: true, limited: true });
  assert.ok(s.limited?.at > 0);
  const mark = s.limited;
  send({ type: "result", is_error: true });   // an API error on the resume isn't the limit lifting
  assert.equal(s.limited, mark);
  writeAuto("t1", { last: 5, tries: 2 });
  send({ type: "result" });
  assert.equal(s.limited, null);
  assert.deepEqual(readAuto("t1"), { last: 0, tries: 0 });
  assert.equal(limitAfter({ is_error: true, interrupted: true }), undefined);   // a Stop keeps it too
});

test("a Stop reads stopped, isn't an error, and makes waiting reports wait for you", () => {
  const { s, c, send } = rig();
  c.reportsRef.current = [{ from: "child" }];
  send({ type: "result", is_error: true, interrupted: true });
  assert.equal(s.entries.at(-1).text, "stopped");
  assert.equal(s.emitted.at(-1).error, false);
  assert.equal(s.wakeDue, false);
  send({ type: "result" });
  assert.equal(s.wakeDue, true);
  assert.equal(resultText({ is_error: true }), "error");
});

test("a result stores the announced session, so a restart resumes it", () => {
  const { c, send } = rig();
  send({ type: "session", id: "s1" });
  assert.equal(localStorage.getItem(c.sessionKey), null);   // nothing on disk yet
  send({ type: "result" });
  assert.equal(localStorage.getItem(c.sessionKey), "s1");
});

// Quit, reaped, limited: what decides which resume a tab is offered.
const quitRow = { tab: "t1", boot: "4f1c", turn: true, agents: [] };
const reapedRow = { tab: "t1", boot: "reaped", turn: true, agents: [{ id: "b1", kind: "local_bash", description: "npm test" }] };

test("a quit row and a reaped row each say what cut them off", () => {
  assert.equal(cutWhy(quitRow), "quit");
  assert.equal(cutWhy(reapedRow), "reaped");
  assert.match(cutLine(quitRow), /^Kestrel quit while this tab was working, which cut off a turn$/);
  assert.match(cutLine(reapedRow), /3 hours with no window on it, which cut off a turn and 1 background command/);
  assert.equal(cutLine(quitRow, { short: true }), "Kestrel quit mid-turn, which cut off a turn");
  assert.match(resumeText(quitRow), /^Kestrel quit while you were working/);
  const reaped = resumeText(reapedRow);
  assert.match(reaped, /^Kestrel closed this session after 3 hours/);
  assert.doesNotMatch(reaped, /quit/);
  assert.match(reaped, /- background command "npm test" \(b1\)/);
});

test("one tab, one resume: a quit or reaped row outranks the usage limit", () => {
  const limited = { at: 1 };
  assert.equal(cutOff({ limited, row: null, busy: false }), "limit");
  assert.equal(cutOff({ limited, row: quitRow, busy: false }), "quit");
  assert.equal(cutOff({ limited, row: reapedRow, busy: false }), "reaped");
  assert.equal(cutOff({ limited: null, row: quitRow, busy: false }), "quit");
  assert.equal(cutOff({ limited, row: quitRow, busy: true }), null);   // resumed: the turn is running
  assert.equal(cutOff({ limited: null, row: null, busy: false }), null);
  assert.match(LIMIT_RESUME_TEXT, /usage limit cut the last turn off/);
});

test("Resume on a resting tab keeps its row until the tab is back", () => {
  const tabs = [{ id: "t1", settled: true }];
  const mounted = (t) => !t.settled;
  assert.equal(interruptedRows([quitRow], tabs, { gone: new Set(), mounted }).length, 0);
  tabs[0].settled = false;
  assert.equal(interruptedRows([quitRow], tabs, { gone: new Set(), mounted }).length, 1);
  assert.equal(interruptedRows([quitRow], tabs, { gone: new Set(["t1"]), mounted }).length, 0);
});

test("a resumed turn's replay re-locks the tab, so the cut-off banner stands aside", () => {
  const { s, c, send } = rig();
  send({ type: "replay_user", text: LIMIT_RESUME_TEXT });
  assert.equal(c.busyRef.current, true);
  assert.equal(cutOff({ limited: { at: 1 }, row: null, busy: s.busy }), null);
  send({ type: "replay_user", text: "later", queued: true });   // a queued one doesn't start a turn
  assert.equal(s.emitted.filter((e) => e.type === "start").length, 1);
});

test("open_tab answers the backend and says what it did", () => {
  const { s, c, send } = rig();
  c.onOpenTabRef.current = () => ({ ok: true, queued: 2 });
  send({ type: "open_tab", request_id: "r1", mode: "general", model: "haiku" });
  assert.deepEqual(s.sent[0], { type: "tab_opened", request_id: "r1", ok: true, queued: 2 });
  assert.equal(s.entries[0].text, "Queued a new general tab on haiku (#2): it starts when a working tab finishes");
});

test("the sent chime waits for the backend's accepted, and a refused message comes back editable", () => {
  const accepted = [];
  const { s, send } = rig({ onAccepted: (n) => accepted.push(n), setInput: (v) => {
    s.input = typeof v === "function" ? v(s.input || "") : v;
  } });
  send({ type: "accepted", nonce: "v1" });
  assert.deepEqual(accepted, ["v1"]);
  send({ type: "held_back", texts: ["turn the lights off"] });
  assert.equal(s.input, "turn the lights off");
});
