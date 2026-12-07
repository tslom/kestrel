import { useState } from "react";
import { postJSON } from "../lib/api";
import { useTicker } from "../lib/poll.js";
import { useWidgetData } from "../lib/refresh";
import { useTimeout } from "../lib/timers.js";
import Icon from "../ui/icons.jsx";

// The music card's player row: what's on, back / play-pause / next, and where it plays.
// Design: DESIGN.md → §8 Spotify → Playback.
const POLL_MS = 15000;
const WAIT_POLL_MS = 2000;
// Spotify's player state trails a command by a moment; re-read once it has caught up.
const SETTLE_MS = 700;

export default function NowPlaying() {
  const { data: got, error: failed, reload: load } = useWidgetData("/api/spotify/player");
  const [note, setNote] = useState(null);
  const [busy, setBusy] = useState(false);
  const [signingIn, setSigningIn] = useState(false);
  const settle = useTimeout();
  const data = failed ? { error: { kind: "failed", message: failed } } : got;
  const waiting = signingIn && data?.error?.kind === "reauth";
  useTicker(load, waiting ? WAIT_POLL_MS : POLL_MS, { catchUp: true });

  const act = (action, extra = {}) => {
    setBusy(true);
    postJSON("/api/spotify/player", { action, ...extra })
      .then((r) => setNote(r.error ? r.error.message : null))
      .catch((e) => setNote(e.message))
      .finally(() => { setBusy(false); settle.start(load, SETTLE_MS); });
  };
  const signIn = () => postJSON("/api/oauth/spotify/start", { open_browser: true })
    .then(() => setSigningIn(true)).catch((e) => setNote(e.message));

  if (!data) return null;
  const err = data.error;
  if (err?.kind === "not_connected") return null;
  if (err?.kind === "reauth") {
    return (
      <div className="np np-ask">
        <p>Playback needs one more Spotify permission. Sign in again to allow it.</p>
        <button className="pbtn go" onClick={signIn} disabled={waiting}>
          {waiting ? "Finish in your browser…" : "Reconnect Spotify"}
        </button>
      </div>
    );
  }
  const st = data.state || {};
  const t = st.track;
  const devices = data.devices || [];
  const here = devices.find((d) => d.active) || st.device;
  return (
    <div className="np" aria-label="Now playing">
      {t?.image ? <img className="np-art" src={t.image} alt="" /> : <span className="np-art blank"><Icon name="music" size={14} /></span>}
      <div className="np-what">
        <span className="np-track">{t ? t.name : err ? "Spotify" : "Nothing playing"}</span>
        <span className="np-artist">{t ? t.artists : err ? err.message : devices.length ? "Press play to resume" : "Open Spotify on a device"}</span>
      </div>
      <div className="np-ctl">
        <button className="icon-btn" title="Previous" aria-label="Previous" disabled={busy || !st.active} onClick={() => act("previous")}><Icon name="skipPrev" size={14} /></button>
        <button className="icon-btn np-play" title={st.playing ? "Pause" : "Play"} aria-label={st.playing ? "Pause" : "Play"}
          disabled={busy} onClick={() => act(st.playing ? "pause" : "play")}><Icon name={st.playing ? "pause" : "play"} size={15} /></button>
        <button className="icon-btn" title="Next" aria-label="Next" disabled={busy || !st.active} onClick={() => act("next")}><Icon name="skipNext" size={14} /></button>
      </div>
      {devices.length > 0 && (
        <select className="np-device" aria-label="Play on" value={here?.id || ""} disabled={busy}
          onChange={(e) => act("transfer", { device: e.target.value })}>
          {!here && <option value="" disabled>Play on…</option>}
          {devices.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
      )}
      {note && <p className="np-note" role="status">{note}</p>}
    </div>
  );
}
