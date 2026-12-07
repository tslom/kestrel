import { useCallback, useEffect, useState } from "react";
import { useTimeout } from "../lib/timers.js";
import { fetchJSON, postJSON } from "../lib/api.js";
import { anyLookById, removeTheme, setAxis, setLook, useLook } from "../lib/look.js";
import { isDark } from "../lib/theme.js";
import { AGENT_STYLES, LOOKS, ROUND, agentsById } from "../looks/index.js";
import { nodeForDetail } from "../lib/turn.js";
import { startReplay } from "../plan/AgentLayer.jsx";

// The look lab: pick variants and record verdicts (app.db /api/looks). Opens from ⌘K. Two axes
// (looks/index.js): colour and agents; a vote is about one, agents stored prefixed (`agents-orbs`).

const AXES = {
  look: { label: "Colour", byId: anyLookById, key: (id) => id },   // a theme's id is its vote key too
  agents: { label: "Agents", byId: agentsById, key: (id) => `agents-${id}` },
};

export default function LookLab({ onClose, view }) {
  // Focus moves in on open so Esc works without a click first.
  const grabFocus = useCallback((el) => el?.focus(), []);
  const { look, agents, themes } = useLook();
  const onTheme = themes.find((t) => t.id === look);
  const [note, setNote] = useState("");
  const [axis, setVoteAxis] = useState("look");   // what the verdict is about (not lib/look's setAxis)
  const [votes, setVotes] = useState({});
  const [saved, setSaved] = useState(null);
  const savedFade = useTimeout();
  const load = () => fetchJSON("/api/looks").then((r) => setVotes(Object.fromEntries(
    (r.looks || []).map((s) => [s.look, s])))).catch(() => {});
  useEffect(() => { load(); }, []);

  // The agent visualizer's replay (plan/AgentLayer.jsx): a recent session's tool calls.
  const [sessions, setSessions] = useState(null);
  const [loadingReplay, setLoadingReplay] = useState(null);
  const [replayNote, setReplayNote] = useState({});
  const pickReplay = () => (sessions ? setSessions(null)
    : fetchJSON("/api/sessions").then((r) => setSessions((Array.isArray(r) ? r : []).slice(0, 14)))
      .catch(() => setSessions([])));
  async function replay(s) {
    setLoadingReplay(s.id);
    try {
      const r = await fetchJSON(`/api/sessions/${encodeURIComponent(s.id)}/transcript`);
      const calls = (r.entries || []).filter((e) => e.kind === "tool")
        .map((e) => ({ name: e.name, detail: e.detail || "", node: nodeForDetail(e.name, e.detail) }))
        .filter((c) => c.node);
      if (!calls.length) { setReplayNote((n) => ({ ...n, [s.id]: "no calls that touch anything" })); return; }
      if (agents === "off") setAxis("agents", "orbs");
      startReplay((s.preview || "a session").slice(0, 48), calls);
      onClose();
    } catch (e) {
      setReplayNote((n) => ({ ...n, [s.id]: `couldn't load: ${e.message}` }));
    } finally { setLoadingReplay(null); }
  }

  const onScreen = { look, agents };
  const target = onScreen[axis];
  const tally = (key) => { const v = votes[key]; return v ? `${v.yes}↑ ${v.no}↓` : ""; };

  async function vote(verdict) {
    if (!verdict && !note.trim()) return;
    await postJSON("/api/looks/votes", { look: AXES[axis].key(target), verdict, note: note.trim(),
      // what else was on screen: colour/agents first, as the column holds 60
      view: [`${look}/${agents}`, view].filter(Boolean).join(" · ").slice(0, 60) });
    setNote("");
    setSaved(verdict > 0 ? "Kept: a yes" : verdict < 0 ? "Kept: a no" : "Note kept");
    savedFade.start(() => setSaved(null), 1800);
    load();
  }

  const notes = votes[AXES[axis].key(target)]?.notes || [];
  return (
    <div className="look-lab ll4" role="dialog" aria-label="Look lab" tabIndex={-1} ref={grabFocus}
         onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
      <div className="ll-head">
        <b>Look lab</b><span className="ll-round">round {ROUND}</span>
        <button className="ll-x" onClick={onClose} aria-label="Close">×</button>
      </div>
      <p className="ll-help">Pick how agents are drawn, or replay a past session to see them.</p>

      <div className="ll-sec">Agents <span className="ll-key">⌥⇧A steps</span></div>
      <div className="ll-chips" role="radiogroup" aria-label="Agent visualizer">
        {AGENT_STYLES.map((t) => (
          <button key={t.id} role="radio" aria-checked={t.id === agents} className={t.id === agents ? "on" : ""}
            onClick={() => setAxis("agents", t.id)} title={t.question}>
            <span>{t.name}</span><span className="ll-tally">{tally(AXES.agents.key(t.id))}</span>
          </button>
        ))}
        <button onClick={pickReplay} title="Play a past session's tool calls through the visualizer">
          <span>Replay a session…</span></button>
      </div>
      <p className="ll-cuts">{agentsById(agents).question}</p>
      {sessions && (
        <ul className="ll-sessions">
          {sessions.length === 0 && <li className="ll-q">No sessions found.</li>}
          {sessions.map((s) => (
            <li key={s.id}><button onClick={() => replay(s)} disabled={loadingReplay === s.id}>
              <span className="ll-sess-when">{new Date(s.mtime * 1000).toLocaleDateString([], { month: "short", day: "numeric" })}</span>
              <span className="ll-sess-what">{loadingReplay === s.id ? "loading…" : s.preview || "(untitled)"}</span>
              {replayNote[s.id] && <span className="ll-q">{replayNote[s.id]}</span>}
            </button></li>
          ))}
        </ul>
      )}


      <div className="ll-sec">Colour <span className="ll-key">round 3</span></div>
      <div className="ll-chips" role="radiogroup" aria-label="Colour">
        {LOOKS.map((l) => (
          <button key={l.id} role="radio" aria-checked={l.id === look} className={l.id === look ? "on" : ""}
            onClick={() => setLook(l.id)} title={l.question}>
            <span>{l.name}</span>
            <span className="ll-tally">{tally(l.id)}</span>
          </button>
        ))}
        {themes.map((t) => (
          <button key={t.id} role="radio" aria-checked={t.id === look} className={t.id === look ? "on" : ""}
            onClick={() => setLook(t.id)} title={t.note || "A theme Kestrel made"}>
            <span className="ll-swatch ll-theme-swatch" aria-hidden="true"
              style={{ background: t.dark.surface || t.dark.desk || "var(--paper-raise)", color: t.dark.accent || "var(--accent)" }} />
            <span>{t.name}</span>
            <span className="ll-tally">{tally(t.id)}</span>
          </button>
        ))}
      </div>
      <p className="ll-cuts">
        {onTheme ? (
          <>{onTheme.note || "A theme Kestrel made."}{" "}
            <a href={`#specimen/${isDark() ? "dark" : "light"}/${onTheme.id}`} target="_blank" rel="noreferrer">Specimen</a>
            {" · "}<button className="ll-link" onClick={() => removeTheme(onTheme.id)}>Remove it</button></>
        ) : "Ask Kestrel for colours (\"make it warmer\") and the theme lands here: colour roles only, contrast-checked, and it has to look at a screenshot before it answers."}
      </p>

      <div className="ll-vote">
        <div className="ll-on">Your verdict on the
          <span className="ll-seg ll-axis" role="group" aria-label="What the verdict is about">
            {Object.entries(AXES).map(([k, a]) => (
              <button key={k} className={axis === k ? "on" : ""} aria-pressed={axis === k}
                onClick={() => setVoteAxis(k)}>{a.label}</button>
            ))}
          </span>
          <b>{AXES[axis].byId(target).name}</b>
        </div>
        <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3}
          placeholder="What works, what doesn't, what to keep from it…" />
        <div className="ll-btns">
          <button className="go" onClick={() => vote(1)}>Like it</button>
          <button onClick={() => vote(-1)}>Not it</button>
          <button onClick={() => vote(0)} disabled={!note.trim()}>Just the note</button>
          {saved && <span className="ll-saved">{saved}</span>}
        </div>
      </div>
      {notes.length > 0 && (
        <ul className="ll-notes">
          {notes.slice(0, 4).map((n) => (
            <li key={n.id}><span>{n.verdict > 0 ? "↑" : n.verdict < 0 ? "↓" : "·"}</span> {n.note || "(no note)"}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
