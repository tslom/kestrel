import { useEffect, useRef, useState } from "react";
import { fetchJSON, postJSON } from "./api";
import { attentionOf } from "./turn.js";
import { useTicker } from "./poll.js";
import { cue } from "./sounds.js";

// The title's "(2) Kestrel", the Dock badge and a tone: news from tabs while you're elsewhere (DESIGN.md → Tab attention).
const WANTS = new Set(["waiting", "yourturn"]);
const BASE_TITLE = "Kestrel";
const MEETING_POLL_MS = 60000;

export const wantsYou = (tabs, turns) => tabs.filter((t) => WANTS.has(attentionOf(turns[t.id], false))).length;

/** The cue a tab's move from one state to the next deserves, if any. */
export function cueFor(was, now, turn) {
  if (was === now || was == null) return null;
  if (now === "waiting") return "needs";
  if (now === "yourturn") return "yourturn";
  if (was === "working" && (now === "idle" || now === "unread")) return turn?.last?.error ? "error" : "done";
  return null;
}

export function useMeeting() {
  const [meeting, setMeeting] = useState(null);
  useTicker(() => fetchJSON("/api/attention/meeting").then(setMeeting).catch(() => {}), MEETING_POLL_MS,
            { catchUp: true, whenHidden: true });
  return meeting;
}

export const AWAY_MS = 10 * 60 * 1000;

/** What changed while the window was elsewhere AWAY_MS+ (a real sync: focus and visibility are the browser's). */
export function useRecap(tabs, turns) {
  const [recap, setRecap] = useState(null);
  const live = useRef(null);
  live.current = { tabs, turns };
  const left = useRef(null);
  useEffect(() => {
    const away = () => {
      if (left.current) return;
      const { tabs: ts, turns: tu } = live.current;
      left.current = { at: Date.now(), states: Object.fromEntries(ts.map((t) => [t.id, attentionOf(tu[t.id], false)])) };
    };
    const back = () => {
      const was = left.current;
      left.current = null;
      if (!was || Date.now() - was.at < AWAY_MS) return;
      const { tabs: ts, turns: tu } = live.current;
      const items = ts.map((tab) => {
        const now = attentionOf(tu[tab.id], false);
        const kind = now === "waiting" ? "needs" : now === "yourturn" ? "yourturn"
          : was.states[tab.id] === "working" && (now === "idle" || now === "unread") ? "done" : null;
        return kind && { tab, kind };
      }).filter(Boolean);
      setRecap({ items, away: Date.now() - was.at });
    };
    const vis = () => (document.hidden ? away() : back());
    window.addEventListener("blur", away);
    window.addEventListener("focus", back);
    document.addEventListener("visibilitychange", vis);
    return () => {
      window.removeEventListener("blur", away);
      window.removeEventListener("focus", back);
      document.removeEventListener("visibilitychange", vis);
    };
  }, []);
  return [recap, () => setRecap(null)];
}

export function useAttention(tabs, turns) {
  const n = wantsYou(tabs, turns);
  const meeting = useMeeting();
  const states = tabs.map((t) => `${t.id}:${attentionOf(turns[t.id], false)}`).join(",");
  const sent = useRef(null);
  const seen = useRef(null);
  // A real sync: the window title, the native Dock badge and the speaker live outside React.
  useEffect(() => {
    document.title = n ? `(${n}) ${BASE_TITLE}` : BASE_TITLE;
    if (sent.current !== n) {
      sent.current = n;
      postJSON("/api/attention/badge", { count: n }).catch(() => {});
    }
    const now = Object.fromEntries(states.split(",").filter(Boolean).map((s) => s.split(":")));
    if (seen.current) {
      const kinds = Object.entries(now).map(([id, st]) => cueFor(seen.current[id], st, turns[id])).filter(Boolean);
      const kind = ["needs", "yourturn", "error", "done"].find((k) => kinds.includes(k));
      if (kind) cue(kind, { meeting: !!meeting?.on });
    }
    seen.current = now;
  }, [n, states, turns, meeting]);
  return { n, meeting };
}
