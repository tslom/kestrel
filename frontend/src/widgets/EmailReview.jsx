import { useCallback, useEffect, useRef, useState } from "react";
import { shortLabel } from "../lib/emailPin.js";
import { fetchJSON, postJSON } from "../lib/api";
import { broadcastRefresh } from "../lib/refresh";
import { offerUndo } from "../lib/undo.js";
import Icon from "../ui/icons.jsx";

// The review queue's state and actions, and its row and triage bar, for the Email sheet's Review view.
// Archive/unsubscribe/keep file under the label via POST /api/email/{id}/action; the row leaves on success.
// Design: DESIGN.md → `frontend/src/widgets/EmailReview.jsx`.

export function fmtWhen(iso) {
  const d = new Date(iso);
  const sameDay = d.toDateString() === new Date().toDateString();
  return sameDay
    ? d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
    : d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
}

const ACTION_LABELS = { archive: "Archive", unsubscribe: "Unsub", keep: "Keep" };
export const KEYS = { archive: "e", unsubscribe: "u", keep: "k" };
// Undo toast wording (`performed` is the capability for an unsubscribe, so those map too).
const PAST = { archive: "Archived", keep: "Kept", unsubscribe: "Unsubscribed",
               one_click: "Unsubscribed", mailto: "Unsubscribed", delete: "Deleted" };

/** The recommendation a press of ↵ carries out: a learned unsubscribe with no header archives instead. */
export const recFor = (card) =>
  card.action === "unsubscribe" && card.unsubscribe === "none" ? "archive" : card.action;

export function useReviewQueue() {
  const [queue, setQueue] = useState(null);
  const [labels, setLabels] = useState([]);
  const [error, setError] = useState(null);
  const [refreshing, setRefreshing] = useState(false);
  const [busy, setBusy] = useState(null);           // id of the row with a write in flight
  // The ref is the undo stack, state only mirrors it: an updater reading the top saw `undefined`.
  const stackRef = useRef([]);
  const [undoStack, setUndoStack] = useState([]);
  const setStack = useCallback((next) => { stackRef.current = next; setUndoStack(next); }, []);

  const load = useCallback(() => {
    fetchJSON("/api/email/queue")
      .then((q) => { setQueue(q); setError(null); })
      .catch((e) => setError(e.message));
  }, []);

  useEffect(() => {
    load();
    fetchJSON("/api/email/labels").then(setLabels).catch(() => setLabels([]));
  }, [load]);

  const hide = useCallback((id) => {
    broadcastRefresh("email");
    setQueue((q) => q && { ...q, count: q.count - 1, cards: q.cards.filter((c) => c.id !== id) });
  }, []);

  // Optimistic removal from the stack so a double press can't fire the same undo twice.
  const undoEntry = useCallback((entry) => {
    if (!entry || !stackRef.current.includes(entry)) return;
    setStack(stackRef.current.filter((x) => x !== entry));
    fetchJSON(`/api/email/${entry.id}/undo`, { method: "POST" })
      .then((res) => {
        setError(res.unsubscribe_sent ? "Un-archived — but the unsubscribe request was already sent." : null);
        load();
        broadcastRefresh("email");
      })
      .catch((e) => { setError(e.message); setStack([...stackRef.current, entry]); });
  }, [load, setStack]);

  const act = useCallback((card, action, label) => {
    // A request that reaches the sender waits out the undo window; "link" only opens a page.
    if (action === "unsubscribe" && ["one_click", "mailto"].includes(card.unsubscribe)) {
      hide(card.id);
      offerUndo({
        label: `Unsubscribing from ${card.from_name || card.from_addr}`,
        commit: () => postJSON(`/api/email/${card.id}/action`, { action: "unsubscribe", label })
          .then((res) => { setStack([...stackRef.current, { id: card.id, action: res.performed }]); broadcastRefresh("email"); })
          .catch((e) => { setError(e.message); load(); }),
        undo: () => load(),
      });
      return;
    }
    if (action === "unsubscribe" && card.unsubscribe === "none") return;
    setBusy(card.id);
    postJSON(`/api/email/${card.id}/action`, { action, label })
      .then((res) => {
        if (res.performed === "link" && res.open_url) { window.open(res.open_url, "_blank", "noopener"); return; }
        const entry = { id: card.id, action: res.performed };
        setStack([...stackRef.current, entry]);
        offerUndo({
          label: `${PAST[res.performed] || res.performed} “${card.subject || "message"}”`,
          askId: queue?.count === 1 ? "email:review" : undefined,
          undo: () => undoEntry(entry),
        });
        hide(card.id);
      })
      .catch((e) => setError(e.message))
      .finally(() => setBusy(null));
  }, [hide, load, queue?.count, setStack, undoEntry]);

  // Gmail sync + server-side summaries; can take a minute.
  const refresh = () => {
    setRefreshing(true);
    fetchJSON("/api/email/queue/refresh", { method: "POST" })
      .then(() => { setError(null); load(); broadcastRefresh("email"); })
      .catch((e) => setError(e.message))
      .finally(() => setRefreshing(false));
  };

  return { queue, labels, error, refreshing, busy, act, refresh,
           undo: () => undoEntry(stackRef.current[stackRef.current.length - 1]),
           last: undoStack[undoStack.length - 1] };
}

function LabelPicker({ labels, current, onPick }) {
  const [draft, setDraft] = useState("");
  return (
    <div className="email-labels">
      {labels.map((l) => (
        <button key={l.name} title={l.use || l.name}
          className={`chip${current === l.name ? " active" : ""}`}
          onClick={() => onPick(l.name)}>
          {shortLabel(l.name)}
        </button>
      ))}
      <input value={draft} placeholder="new label…"
        title="A new label under Filed/ — use / to nest (Courses/CSCI 104)"
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter" && draft.trim()) onPick(`Filed/${draft.trim()}`); }} />
    </div>
  );
}

/** The selected message's decision, over its reader: the three actions, the recommendation, the label. */
export function TriageBar({ card, labels, label, onLabel, busy, onAct }) {
  const [picking, setPicking] = useState(false);
  const rec = recFor(card);
  const corrected = label !== card.label;
  const btn = (action) => (
    <button key={action} className={`pbtn${rec === action ? " go" : ""}`}
      disabled={busy || (action === "unsubscribe" && card.unsubscribe === "none")}
      title={action === "unsubscribe" ? { one_click: "One-click unsubscribe (RFC 8058)", mailto: "Unsubscribe by email via Gmail",
        link: "Opens the sender's unsubscribe page", none: "No List-Unsubscribe header" }[card.unsubscribe] : undefined}
      onClick={() => onAct(action)}>
      {ACTION_LABELS[action]}<kbd>{KEYS[action].toUpperCase()}</kbd>
    </button>
  );
  return (
    <div className="triage">
      <div className="triage-row">
        {["archive", "unsubscribe", "keep"].map(btn)}
        <button className={`email-label${label ? "" : " none"}${corrected ? " corrected" : ""}`}
          aria-expanded={picking} onClick={() => setPicking((v) => !v)}
          title={label ? `Filed under ${label}${corrected ? " (your pick)" : card.label_basis === "sender" ? ` — ${card.label_why}` : ""}` : "Pick a label"}>
          <Icon name="tag" size={11} /> {label ? shortLabel(label) : "no label"} <Icon name="chevronDown" size={11} />
        </button>
      </div>
      {card.summary && <p className="triage-ai"><span className="ai-tag">AI</span>{card.summary}</p>}
      {card.why && card.basis !== "default" && <p className="triage-why">{card.why}</p>}
      {picking && <LabelPicker labels={labels} current={label} onPick={(n) => { onLabel(n); setPicking(false); }} />}
    </div>
  );
}
