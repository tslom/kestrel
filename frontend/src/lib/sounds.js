// Short tones made in the page, no audio files: one per kind of news (DESIGN.md → Tab attention).
// Played only while Kestrel isn't in front and not during a call; each kind mutes on its own.
export const CUES = [
  ["needs", "Needs you", "a card is asking"],
  ["yourturn", "Your turn", "a reply ended on a question"],
  ["done", "Done", "a turn finished cleanly"],
  ["error", "Error", "a turn failed"],
];
const NOTES = {
  needs: [[1318.5, 0, 0.09], [1760, 0.11, 0.12]],               // E6 then A6, quick: look now
  yourturn: [[1046.5, 0, 0.12], [1318.5, 0.13, 0.18]],          // C6 then E6, rising
  done: [[523.3, 0, 0.14], [659.3, 0.09, 0.14], [784, 0.18, 0.22]],   // a soft C major
  error: [[440, 0, 0.16], [329.6, 0.15, 0.26]],                 // A4 down to E4
};
const KEY = "kestrel.sounds";

export function soundPrefs() {
  try { return { needs: true, yourturn: true, done: true, error: true, ...JSON.parse(localStorage.getItem(KEY) || "{}") }; }
  catch { return { needs: true, yourturn: true, done: true, error: true }; }
}

export function setSoundPref(kind, on) {
  localStorage.setItem(KEY, JSON.stringify({ ...soundPrefs(), [kind]: on }));
}

let ctx = null;

/** Play a cue now, whatever the focus (Settings' preview); `cue()` is the gated one. */
export function play(kind) {
  const notes = NOTES[kind];
  if (!notes) return;
  try {
    ctx ??= new AudioContext();
    const t0 = ctx.currentTime + 0.02;
    for (const [freq, at, len] of notes) {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = kind === "error" ? "triangle" : "sine";
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0, t0 + at);
      gain.gain.linearRampToValueAtTime(0.12, t0 + at + 0.01);
      gain.gain.exponentialRampToValueAtTime(0.0001, t0 + at + len);
      osc.connect(gain).connect(ctx.destination);
      osc.start(t0 + at);
      osc.stop(t0 + at + len + 0.02);
    }
  } catch { /* no audio device: silence is fine */ }
}

/** A cue for news that arrived while you were elsewhere: muted in front, in a meeting, or by choice. */
export function cue(kind, { meeting = false } = {}) {
  if (meeting || !soundPrefs()[kind]) return;
  if (!document.hidden && document.hasFocus()) return;
  play(kind);
}
