// The console socket's frames (console/Console.jsx) as plain functions: tests/consoleFrames.test.mjs drives them.
// handleFrame dispatches one frame against an explicit context of setters, refs and callbacks; the log's
// changes are pure reducers over the entries list. DESIGN.md → `frontend/src/lib/consoleFrames.js`.
import { writeAuto } from "./autoResume.js";
import { nerdBits, nerdStats, rememberDefault, rememberModels } from "./consolePrefs.js";

export const BYPASS = "bypassPermissions";

// 34_100 -> "34.1k" (turn footer is one line).
export const compact = (n) => (n < 1000 ? `${n}`
  : n < 100_000 ? `${(n / 1000).toFixed(1)}k` : `${Math.round(n / 1000)}k`);

// A reply that began before the stream named its model is this one's.
export function withModel(prev, model) {
  const last = prev[prev.length - 1];
  return last?.kind === "text" && !last.model
    ? [...prev.slice(0, -1), { ...last, model }] : prev;
}

// The `!` command's block: its pty, its output, how it ended.
export function withShell(prev, msg) {
  const at = prev.findLastIndex((e) => e.kind === "shell");
  if (at < 0) return prev;
  const e = prev[at];
  const next = msg.type === "shell_tty" ? { ...e, ttyId: msg.id }
    : msg.type === "shell_output" ? { ...e, output: e.output + msg.text }
      : { ...e, code: msg.code, background: !!msg.background };
  return [...prev.slice(0, at), next, ...prev.slice(at + 1)];
}

// Your message's rewind point lands on the newest message without one.
export function withCheckpoint(prev, id) {
  const at = prev.findLastIndex((e) => e.kind === "user");
  if (at < 0 || prev[at].checkpoint) return prev;
  const next = [...prev];
  next[at] = { ...prev[at], checkpoint: id };
  return next;
}

export const afterRewound = (prev, msg) => prev.map((e) => (e.kind === "user" && e.checkpoint === msg.id
  ? { ...e, rewind: msg.ok ? "done" : { error: msg.error } } : e));

// The footer under a finished turn: "done · 4.2s · 12.0k in · 800 out".
export function resultText(msg, { nerd = false } = {}) {
  const bits = [msg.interrupted ? "stopped" : msg.is_error ? "error" : "done"];
  if (msg.duration_ms != null) bits.push(`${(msg.duration_ms / 1000).toFixed(1)}s`);
  if (msg.tokens_in) bits.push(`${compact(msg.tokens_in)} in`);
  if (msg.tokens_out) bits.push(`${compact(msg.tokens_out)} out`);
  // Stats for nerds (Settings): the turn's speed, app/console_stats.py.
  if (msg.stats && nerd) bits.push(...nerdBits(msg.stats));
  return bits.join(" · ");
}

// What a turn's result says about the tab being cut off: mark it limited, clear the mark, or leave it.
export function limitAfter(msg, now = Date.now()) {
  if (msg.limited) return { at: now };
  return msg.is_error ? undefined : null;
}

// The log after the frames that land in it as rows; anything else leaves it as it was.
function settleBy(e, msg, resolved, lostFields) {
  if (msg.by !== "phone") return { ...e, resolved: e.tentative ? e.resolved : resolved, tentative: false };
  return { ...e, ...(e.tentative ? lostFields : {}), resolved, by: "phone", tentative: false, lostRace: !!e.tentative };
}

export function logAfter(prev, msg, { quiet = false, nerd = false } = {}) {
  if (msg.type === "tool_use") {
    // The question card is this one's display; a raw-JSON chip above it would repeat it.
    if (msg.name === "AskUserQuestion") return prev;
    // A subagent's call is marked ↳ so the tally reads "Agent ↳Read×12", not the parent reading twelve files.
    return [...prev, { kind: "tool", name: msg.parent ? `↳${msg.name}` : msg.name,
                       detail: msg.detail, desc: msg.desc, raw: msg.raw, id: msg.id }];
  }
  // run_script's result shows under its script (console_code); no other result carries text.
  if (msg.type === "tool_result" && typeof msg.text === "string") {
    const at = prev.findLastIndex((e) => e.kind === "tool" && e.id === msg.id);
    if (at < 0) return prev;
    return [...prev.slice(0, at), { ...prev[at], result: msg.text, error: msg.is_error },
            ...prev.slice(at + 1)];
  }
  if (msg.type === "permission_request")
    return [...prev, {
      kind: "perm", requestId: msg.request_id, tool: msg.tool,
      input: msg.input, inputs: msg.inputs || (msg.input ? [msg.input] : []),
      plan: msg.plan, alwaysLabel: msg.always_label, guard: msg.guard,
      alwaysScope: msg.always_scope || "session",
      // What the ids in `inputs` name, what yes costs, Claude's lead-in sentence; `inputs` stays for the raw view.
      preview: msg.preview || null, danger: msg.danger || null,
      why: msg.why || null, explain: msg.explain || null,
      resolved: null, always: false, reason: "",
    }];
  if (msg.type === "permission_explained") {
    const at = prev.findLastIndex((e) => e.kind === "perm" && e.requestId === msg.request_id);
    if (at < 0) return prev;
    return [...prev.slice(0, at), { ...prev[at], explain: msg.explain || null }, ...prev.slice(at + 1)];
  }
  // The server names the answer that won (console_link.settle_answer): it overrides a desk click still in flight.
  if (msg.type === "permission_answered")
    return prev.map((e) => (e.kind === "perm" && e.requestId === msg.request_id && (e.resolved === null || e.tentative)
      ? settleBy(e, msg, !!msg.allow, { always: false, reason: "" }) : e));
  if (msg.type === "question_answered")
    return prev.map((e) => (e.kind === "ask" && e.requestId === msg.request_id && (e.resolved == null || e.tentative)
      ? settleBy(e, msg, msg.answers || false, {}) : e));
  // What the turn changed; arrives just before the result, so it lands inside that turn's block.
  if (msg.type === "changes")
    return [...prev, { kind: "changes", items: msg.items || [] }];
  // A dev turn's lines (console_diff), after its ledger.
  if (msg.type === "diff")
    return [...prev, { kind: "diff", files: msg.files || [] }];
  if (msg.type === "question_request")
    return [...prev, { kind: "ask", requestId: msg.request_id, questions: msg.questions || [], resolved: null }];
  if (msg.type === "status") {
    // An unasked restart's resume line follows every backend-editing dev turn; hidden unless it carries a ⚠.
    if (quiet && !msg.text.includes("⚠")) return prev;
    return [...prev, { kind: "status", text: msg.text }];
  }
  if (msg.type === "result")
    return [...prev, { kind: "result", text: resultText(msg, { nerd }) }];
  return prev;
}

// What open_tab's answer reads as in the log.
export function openTabText(msg, answer) {
  if (!answer.ok) return `Couldn't open a tab: ${answer.reason}`;
  const on = [msg.model, msg.effort && `${msg.effort} effort`].filter(Boolean).join(" · ");
  return (answer.queued ? "Queued" : "Handed off to")
    + ` a new ${msg.project ? `dev · ${msg.project.split("/").pop()}` : msg.mode} tab`
    + (on ? ` on ${on}` : "")
    + (answer.queued ? ` (#${answer.queued}): it starts when a working tab finishes`
      : answer.reason ? ` (${answer.reason})` : "");
}

// One frame from the socket. `c` is the console's: built once per socket, so its callbacks are that render's.
export function handleFrame(msg, c) {
  const add = (row) => c.setEntries((prev) => [...prev, row]);
  // Output means the turn is on disk; waiting for the result would lose a long first turn to a restart (blank session).
  if (msg.type === "text_delta" || msg.type === "phase") {
    if (c.announcedRef.current && !localStorage.getItem(c.sessionKey))
      localStorage.setItem(c.sessionKey, c.announcedRef.current);
  }
  if (msg.type === "text_delta") {
    c.bufferText(msg.text);
    return;
  }
  c.flushText();
  if (msg.type === "phase") {
    c.setPhase({ phase: msg.phase, name: msg.name || null });
    return;
  }
  // Stop with no backend turn: this page's "live" turn died with an earlier socket; settle it or Stop does nothing.
  if (msg.type === "idle") {
    c.cutTurn(null);
    return;
  }
  // Resuming a session with no transcript kills the socket, so its id is stored only once a turn produced something.
  if (msg.type === "session") {
    c.setSessionId(msg.id);
    c.announcedRef.current = msg.id;
    if (localStorage.getItem(c.sessionKey)) localStorage.setItem(c.sessionKey, msg.id);
    return;
  }
  if (msg.type === "worktree") {
    const wt = { path: msg.path, branch: msg.branch, base: msg.base };
    c.setWorktree(wt);
    c.emit({ type: "worktree", worktree: wt });
    // Also on the tab, so the window knows the tree is held before the socket is back after a reload (PlanApp's left-behind list).
    c.onWorktree?.(c.tabId, "worktree", wt.path);
    return;
  }
  // What the session runs (console.note_model): the bar's chip.
  if (msg.type === "model") {
    c.setLiveModel(msg.model || null);
    c.liveModelRef.current = msg.model || null;
    if (msg.model) c.setEntries((prev) => withModel(prev, msg.model));
    return;
  }
  if (msg.type === "mode") {
    c.setMode(msg.mode === BYPASS ? "bypass" : msg.mode);
    if ("account" in msg) c.setSessionAccount(msg.account);
    // A (re)connect may change the account: refresh what every picker may run (lib/models.js).
    c.refreshModels();
    if (msg.default_model) { c.setDefaultModel(msg.default_model); rememberDefault(c.profile, msg.default_model); }
    // A retry's fork has started: ask it the retried reply's message.
    const again = c.retryTextRef.current;
    c.retryTextRef.current = null;
    if (again) c.sendTextRef.current?.(again, false, true);
    return;
  }
  // The account can't run the requested model (console note_refusal): pickers learn it; re-answered on the fallback after the result.
  if (msg.type === "model_refused") {
    c.refreshModels();
    add({ kind: "status", text: msg.fallback
      ? `${msg.text}, and the Claude account in use doesn't have it. Answering again with ${msg.fallback}`
      : `${msg.text}, and the Claude account in use has no other model known to work` });
    if (msg.fallback) c.setFallbackDue(msg.fallback);
    return;
  }
  // open_tab: the window decides (it knows how many tabs are working); the answer returns as the tool's result.
  if (msg.type === "open_tab") {
    const answer = c.onOpenTabRef.current?.({ mode: msg.mode, project: msg.project,
                                              brief: msg.brief, from: c.tabId,
                                              model: msg.model || null, effort: msg.effort || null })
      || { ok: false, reason: "this view has no tabs" };
    c.ws.send(JSON.stringify({ type: "tab_opened", request_id: msg.request_id, ...answer }));
    add({ kind: answer.ok ? "handoff" : "status", text: openTabText(msg, answer) });
    return;
  }
  // console_tools.tabs: a close is said in the log (tabs vanishing silently would read as a bug).
  if (msg.type === "tabs") {
    const answer = c.onTabsRef.current?.({ close: msg.close || [], from: c.tabId })
      || { ok: false, text: "this view has no tabs" };
    c.ws.send(JSON.stringify({ type: "tabs_answer", request_id: msg.request_id,
                               ok: answer.ok, text: answer.text }));
    if (answer.closed?.length)
      add({ kind: "status",
        text: `Closed ${answer.closed.length === 1 ? "a tab" : `${answer.closed.length} tabs`}: ${answer.closed.join(", ")} (resumable from sessions)` });
    return;
  }
  // This tab's model following up with a tab it opened (message_tab).
  if (msg.type === "message_tab") {
    const answer = c.onMessageTabRef.current?.({ id: msg.id, text: msg.text, from: c.tabId })
      || { ok: false, text: "this view has no tabs" };
    c.ws.send(JSON.stringify({ type: "message_tab_answer", request_id: msg.request_id,
                               ok: answer.ok, text: answer.text }));
    if (answer.ok)
      add({ kind: "handoff", text: `Followed up with ${answer.label || "a tab"}: ${
        msg.text.length > 140 ? `${msg.text.slice(0, 140)}…` : msg.text}` });
    return;
  }
  if (msg.type === "rate_limit") {
    // Stamped on arrival: chips weigh it against the polled reading by age (the CLI sends one only on a status change).
    const ev = { ...msg, at: Date.now() };
    c.setRateLimits((prev) => ({ ...prev, [msg.rate_limit_type]: ev }));
    c.emit({ type: "rate", msg: ev });
    return;
  }
  // One spoken sentence; never joins the log (the same words arrive as text_delta). One mouth: a background tab doesn't speak.
  if (msg.type === "speech") {
    if (!c.activeRef.current) return;
    c.voice().enqueueSpeech(msg.wav);   // built here, not only by the mic: speakers alone is a setup
    return;
  }
  // A turn nobody sent (a background command finished): its row says what woke it.
  if (msg.type === "tasknote") {
    add({ ...msg, type: undefined, kind: "tasknote" });
    return;
  }
  // The held list (app/console_queue.py), whole each time; a Stop hands held ones back to the prompt; a steered one is now the CLI's.
  if (msg.type === "held") { c.setHolding(msg.items || []); return; }
  if (msg.type === "accepted") { c.onAccepted?.(msg.nonce); return; }
  if (msg.type === "held_back") {
    const back = (msg.texts || []).filter(Boolean);
    if (back.length) c.setInput((cur) => [...back, cur].filter(Boolean).join("\n"));
    return;
  }
  if (msg.type === "steered") {
    c.setQueued((q) => [...q, { id: msg.id, text: msg.text, pills: msg.pills || [] }]);
    return;
  }
  // The user's message that opened a turn an attach is catching up on: the stream never echoes it, so the backend kept it.
  if (msg.type === "replay_user") {
    add({ kind: "user", text: msg.text, pills: msg.pills });
    if (!msg.queued) {
      c.busyRef.current = true;
      c.setBusy(true);
      c.setPhase(null);
      c.emit({ type: "start" });
    }
    return;
  }
  if (msg.type === "turn_start") {
    c.setBusy(true);
    c.setPhase(null);
    c.emit({ type: "start" });
    // A queued message's turn opens with queued_in; a task-woken one with its tasknote row.
    if (!msg.queued && !msg.quiet) add({ kind: "status", text: msg.why || "A background task finished" });
    return;
  }
  // A queued message the CLI just read: out of the queue, into the log between the steps.
  if (msg.type === "queued_in") {
    const q = c.queuedRef.current.find((x) => x.id === msg.id);
    if (!q) return;
    c.setQueued((list) => list.filter((x) => x.id !== msg.id));
    add({ kind: "user", text: q.text, pills: q.pills });
    return;
  }
  if (msg.type === "unqueued") {
    c.unqueuedRef.current(msg.ids || []);
    return;
  }
  // The turn as the window sees it (lib/turn.js), emitted outside the entries updater (must stay pure).
  if (msg.type === "tool_use") {
    // A slow provider call is silent in the room; give the wait a sound.
    if (c.voiceOutRef.current) c.voice().earcon();
    c.setPhase(null);   // its chip says it now
    c.emit({ type: "call", id: msg.id, name: msg.name, detail: msg.detail, raw: msg.raw, parent: msg.parent });
    if (msg.name === "Bash" && /\bgh\s+pr\s+create\b/.test(msg.raw || "")) c.prLinkDueRef.current = c.createdRef(msg.raw);
    if (/worktree_merge$/.test(msg.name || "")) c.mergeCallRef.current = msg.id;
  } else if (msg.type === "tool_result") {
    c.emit({ type: "done", id: msg.id, error: msg.is_error, image: msg.image });
    // The tab's work landed: it can settle once you look away (#91).
    if (msg.id === c.mergeCallRef.current && !msg.is_error) c.onTabSetRef.current?.(c.tabId, "merged", Date.now());
  }
  else if (msg.type === "computer_start") c.emit({ type: "computer", id: msg.id, show: false });
  else if (msg.type === "computer_prompt") c.emit({ type: "computer", id: msg.id, show: msg.show });
  else if (msg.type === "computer_end") c.emit({ type: "computer_end" });
  else if (msg.type === "background") c.emit({ type: "background", items: msg.items });
  else if (msg.type === "suggestion") c.setSuggestion(msg.text);
  // The `!` command's pty, which the block opens a terminal on (ShellBlock).
  else if (msg.type === "shell_tty" || msg.type === "shell_output" || msg.type === "shell_done") {
    c.setEntries((prev) => withShell(prev, msg));
    // No code, not backgrounded: refused before running, so no turn follows to unlock this.
    if (msg.type === "shell_done" && msg.code == null && !msg.background) {
      c.setBusy(false);
      c.emit({ type: "end", error: true });
    }
  } else if (msg.type === "permission_request") {
    if (msg.plan) c.emit({ type: "plan", text: msg.plan });
    c.emit({ type: "waiting", name: msg.tool, requestId: msg.request_id,
             detail: msg.preview?.[0]?.lead || msg.preview?.[0]?.title || "" });
  } else if (msg.type === "permission_answered" || msg.type === "question_answered") {
    c.emit({ type: "answered" });
  } else if (msg.type === "question_request") {
    c.emit({ type: "waiting", name: "AskUserQuestion", question: true,
             requestId: msg.request_id, detail: msg.questions?.[0]?.question || "" });
  } else if (msg.type === "result") {
    // Usage chips re-read on turn end (UsageChips.jsx); so does an open diff pane (the turn may have committed).
    c.turnEnded();
    c.diffReloadRef.current?.();
    if (c.announcedRef.current) localStorage.setItem(c.sessionKey, c.announcedRef.current);
    // The fork now exists and the stored id is it: stop asking for the cut.
    localStorage.removeItem(c.rewindAtKey);
    // A Stop comes back is_error too; stopping a turn isn't it failing.
    c.emit({ type: "end", error: msg.is_error && !msg.interrupted, duration_ms: msg.duration_ms,
             tokens_in: msg.tokens_in, tokens_out: msg.tokens_out });
    // Cut off by the usage window: remembered past a reload so the tab can offer to resume.
    const limited = limitAfter(msg);
    if (limited !== undefined) c.markLimited(limited);
    if (limited === null) writeAuto(c.tabId, null);
    // A mid-turn report is picked up after setBusy(false) renders (wakeDue); a Stop makes reports wait for you.
    c.setWakeDue((c.reportsRef.current.length > 0 || c.prNotesRef.current.length > 0) && !msg.interrupted);
    // The turn opened a PR: watch it (found from the tree's branch).
    if (c.prLinkDueRef.current != null) {
      const ref = c.prLinkDueRef.current;
      c.prLinkDueRef.current = null;
      if (!c.prwRef.current.watching) c.prwRef.current.link(ref).then((r) => r.pr && add(
        { kind: "status", text: `Watching PR #${r.pr.number}: this tab wakes when its checks, reviews, comments or conflicts change.` }));
    }
    c.setBusy(false);
    c.setPhase(null);
  }
  // What the session loaded, at connect (a dev tab's repo skills/plugins included). Authoritative: replaces the scan and init names, short of local /help.
  if (msg.type === "session_info") {
    if (msg.version) c.setCliVersion(msg.version);
    if (msg.models?.length) { c.setModels(msg.models); rememberModels(c.profile, msg.models); }
    if (msg.output_styles) c.setStyles(msg.output_styles);
    // help and mcp are answered here, not by the CLI.
    const loaded = (msg.commands || []).filter((x) => x.name && x.name !== "help" && x.name !== "mcp");
    if (loaded.length) {
      c.setCommands((prev) => {
        const byName = new Map(prev.map((x) => [x.name, x]));
        for (const x of loaded)
          byName.set(x.name, { name: x.name, description: x.description, argument_hint: x.argument_hint,
                               scope: x.builtin ? "builtin" : "loaded", kind: "command" });
        return [...byName.values()];
      });
    }
    return;
  }
  // A call changed what these cards show. Any tab's: they're all mounted.
  if (msg.type === "refresh") { c.refreshSoon(msg.topics || []); return; }
  if (msg.type === "context") { c.setCtx(msg); return; }
  if (msg.type === "tasks") { c.setTasks(msg.items || []); return; }
  if (msg.type === "agents") {
    c.setAgents(msg.items || []);
    c.emit({ type: "agents", items: msg.items || [] });
    return;
  }
  if (msg.type === "mcp") {
    c.setMcp((m) => (m ? { servers: msg.servers || [], error: msg.error, loading: false } : m));
    return;
  }
  if (msg.type === "checkpoint") {
    c.setEntries((prev) => withCheckpoint(prev, msg.id));
    return;
  }
  if (msg.type === "rewound") {
    c.setEntries((prev) => afterRewound(prev, msg));
    if (msg.ok) {   // the pane would show the tree before it
      c.setDiffOpen(null);
      c.diffReloadRef.current = null;
    }
    const then = c.thenConversationRef.current;
    c.thenConversationRef.current = null;
    if (then?.checkpoint === msg.id && msg.ok) c.rewindConversationRef.current?.(then);
    return;
  }
  if (msg.type === "commands") {
    c.setCommands((prev) => {
      const known = new Set(prev.map((x) => x.name));
      const added = (msg.commands || [])
        .filter((n) => !known.has(n))
        .map((n) => ({ name: n, description: "", argument_hint: "", scope: "session", kind: "command" }));
      return added.length ? [...prev, ...added] : prev;
    });
    return;
  }
  // Read outside the updater, which must stay pure.
  const sessionStart = msg.type === "status" && /^(New|Resumed|Rewound) session\b/.test(msg.text);
  const quiet = sessionStart && c.quietResumeRef.current && msg.text.startsWith("Resumed");
  if (sessionStart) c.quietResumeRef.current = false;
  const nerd = msg.type === "result" && !!msg.stats && nerdStats();
  c.setEntries((prev) => logAfter(prev, msg, { quiet, nerd }));
}
