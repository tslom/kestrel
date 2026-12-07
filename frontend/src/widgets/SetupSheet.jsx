import { useState } from "react";
import { fetchJSON, postJSON } from "../lib/api";
import { useVisiblePoll } from "../lib/poll.js";
import { useLoad, useWidgetData } from "../lib/refresh.js";

// Setup (app/permissions.py): what Kestrel needs from this Mac, live. The same list is the
// first-run sheet and Settings → Setup; a later section can list provider installs.

const POLL_MS = 3000;   // a toggle in System Settings shows up while you're still looking
export const SEEN_KEY = "kestrel.setup.seen";
const STATE = { granted: "On", missing: "Off", unasked: "Not asked yet", unknown: "Can't tell",
  not_needed: "Not needed (voice off)" };

function Item({ item, onDone }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const run = () => {
    setBusy(true); setError(null);
    // The mic is the page's own ask: WebKit shows the prompt and the grant lands on Kestrel.
    const go = item.action.kind === "page"
      ? navigator.mediaDevices.getUserMedia({ audio: true }).then((s) => s.getTracks().forEach((t) => t.stop()))
      : postJSON(`/api/setup/${item.id}/fix`, {});
    go.catch((e) => setError(e.message)).finally(() => { setBusy(false); onDone(); });
  };
  return (
    <div className={`setup-item ${item.state}`} data-setup={item.id}>
      <span className={`setup-dot ${item.state}`} aria-hidden="true" />
      <div className="set-what">
        <span>{item.title} <em className="setup-state">{STATE[item.state] || item.state}</em></span>
        <small>{item.reason}</small>
        {item.detail && item.state !== "granted" && <small className="setup-detail">{item.detail}</small>}
        {error && <small className="setup-detail bad">{error}</small>}
      </div>
      <div className="set-how">
        {item.action && (
          <button className={`pbtn${item.action.kind === "open" ? "" : " go"}`} disabled={busy} onClick={run}>
            {busy ? "…" : item.action.label}
          </button>
        )}
      </div>
    </div>
  );
}

export function SetupList() {
  const { data, error, reload } = useWidgetData("/api/setup");
  useVisiblePoll(reload, POLL_MS);
  if (error && !data) return <p className="set-note bad">{error}</p>;
  if (!data) return <p className="set-note">Checking…</p>;
  return (
    <div className="setup">
      {!data.in_app && (
        <p className="set-note warn">This server wasn't started by Kestrel.app, so these are the grants of whatever started it.</p>
      )}
      {data.sections.map((s) => (
        <section key={s.id} className="setup-sec" aria-label={s.title}>
          {s.items.map((i) => <Item key={i.id} item={i} onDone={reload} />)}
        </section>
      ))}
    </div>
  );
}

export default function SetupSheet() {
  return (
    <div className="setup-sheet">
      <p className="setup-lede">
        Kestrel asks macOS for these once, here, so nothing stops you mid-task. Each one is used only
        for what it says. You can come back from Settings → Setup.
      </p>
      <SetupList />
    </div>
  );
}

// First launch only: opens the sheet once when something is still off. No effect of its own;
// the load is useLoad's.
export function SetupNudge({ onOpen }) {
  useLoad(() => {
    if (localStorage.getItem(SEEN_KEY)) return null;
    return fetchJSON("/api/setup").then((d) => {
      localStorage.setItem(SEEN_KEY, "1");
      if (d.missing > 0) onOpen("setup");
    }).catch(() => {});
  });
  return null;
}
