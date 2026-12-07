import { useState } from "react";
import { fetchJSON, postJSON } from "../lib/api";
import { useTicker } from "../lib/poll.js";

// One-click re-login, wherever a lapsed login shows: a chat link `kestrel:connect/<kind>/<account>`
// (ui/markdown.jsx) or a card. The backend opens the consent page; this polls until it lands.

const POLL_MS = 2000;
const GIVE_UP_MS = 5 * 60 * 1000;
export const CONNECT_HREF = /^kestrel:connect\/(google|spotify)\/([\w-]+)$/;

export function Lapsed({ conn }) {
  if (!conn?.action || conn.state === "ok") return null;
  return (
    <div className="lapsed-login" role="status">
      <p>{conn.detail}</p>
      <Reconnect kind={conn.action.kind === "spotify" ? "spotify" : "google"}
        account={conn.action.account || "personal"} />
    </div>
  );
}

export default function Reconnect({ kind, account, children }) {
  const [state, setState] = useState("idle");   // idle | waiting | done | failed
  const [since, setSince] = useState(0);
  const [error, setError] = useState(null);

  const check = () => fetchJSON("/api/status").then((d) => {
    const fixed = d.sources.some((s) => s.auth?.kind === kind
      && (kind === "spotify" || s.auth.account === account) && s.auth.authorized);
    if (fixed) setState("done");
    else if (Date.now() - since > GIVE_UP_MS) setState("idle");
  }).catch(() => {});
  useTicker(check, state === "waiting" ? POLL_MS : null, { catchUp: true });

  const start = () => {
    setError(null);
    postJSON(kind === "spotify" ? "/api/oauth/spotify/start" : "/api/oauth/start",
      kind === "spotify" ? { open_browser: true } : { account, open_browser: true })
      .then(() => { setSince(Date.now()); setState("waiting"); })
      .catch((e) => { setError(e.message); setState("failed"); });
  };

  const label = children || `Reconnect ${kind === "spotify" ? "Spotify" : `Google (${account})`}`;
  return (
    <span className={`reconnect ${state}`}>
      {state === "done"
        ? <span className="reconnect-done">Reconnected</span>
        : <button className="pbtn go" onClick={start} disabled={state === "waiting"}>{label}</button>}
      {state === "waiting" && <span className="reconnect-note">Finish signing in in your browser…</span>}
      {error && <span className="reconnect-note bad">{error}</span>}
    </span>
  );
}
