import { useCallback, useEffect, useState } from "react";
import { fetchJSON, postJSON } from "../lib/api";
import { broadcastRefresh, useWidgetData } from "../lib/refresh";
import { useVisiblePoll } from "../lib/poll.js";
import { CUES, play, setSoundPref, soundPrefs } from "../lib/sounds.js";
import { CORD_KEY } from "../console/ScreenshotCord.jsx";
import { modeKey, NERD_KEY } from "../lib/consolePrefs.js";
import Schedules from "./Schedules.jsx";
import ModelDefaults from "./ModelDefaults.jsx";
import { AUTO_KEY } from "../lib/autoResume.js";
import Providers from "./Providers.jsx";
import ClaudeAccounts from "./ClaudeAccounts.jsx";
import PhoneAccess from "./PhoneAccess.jsx";
import { SetupList } from "./SetupSheet.jsx";
import { setThemeChoice, themeChoice } from "../lib/theme";
import { setAxis, useLook } from "../lib/look.js";
import { AGENT_STYLES } from "../looks/index.js";
import Icon from "../ui/icons.jsx";

// Settings: choices made once; nothing a card or the console bar does better. Preferences are per-browser
// localStorage; the Claude login belongs to the CLI and is only asked about (app/claude_account.py).

const POLL_MS = 1500;
const PLAN = { pro: "Pro", max: "Max", team: "Team", enterprise: "Enterprise" };
const SEGMENTS = [["system", "System"], ["light", "Light"], ["dark", "Dark"]];
// "never ask" is left out on purpose: the console bar is the one place it can
// be turned on, because that's where its warning is.
const MODES = [["default", "ask"], ["auto", "auto"]];

const fmtDay = (iso) => new Date(iso).toLocaleDateString([], { month: "short", day: "numeric" });

// The sidebar, System Settings' shape (DESIGN.md → Tiles): one section shows at a time, remembered per browser.
const SECTIONS = [
  ["accounts", "Claude accounts", "star", "var(--sys-orange)"],
  ["models", "Models", "flask", "var(--sys-purple)"],
  ["providers", "Outside models", "sparkle", "var(--sys-blue)"],
  ["appearance", "Appearance", "moon", "var(--sys-indigo)"],
  ["tabs", "Console tabs", "sliders", "var(--sys-gray)"],
  ["usage", "Usage", "clock", "var(--sys-cyan)"],
  ["sounds", "Sounds & calls", "volume", "var(--sys-yellow)"],
  ["voice", "Voice", "mic", "var(--sys-pink)"],
  ["music", "Music", "music", "var(--sys-teal)"],
  ["schedules", "Scheduled prompts", "calendar", "var(--sys-red)"],
  ["phone", "Phone", "message", "var(--sys-green)"],
  ["setup", "Setup", "checkCircle", "var(--sys-teal)"],
  ["sources", "Sources", "refresh", "var(--sys-pink)"],
];
const SECTION_KEY = "settings_section";

function Section({ title, children }) {
  return <section className="set-sec"><h3>{title}</h3><div className="set-body">{children}</div></section>;
}

function Row({ label, hint, children }) {
  return (
    <div className="set-row">
      <div className="set-what"><span>{label}</span>{hint && <small>{hint}</small>}</div>
      <div className="set-how">{children}</div>
    </div>
  );
}

function ClaudeAccount() {
  const [data, setData] = useState(null);
  const [asking, setAsking] = useState(false);   // the step before the browser opens
  const [email, setEmail] = useState("");
  const [error, setError] = useState(null);
  const load = useCallback(() => fetchJSON("/api/console/account").then(setData)
    .catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);

  const state = data?.login.state;
  useEffect(() => {
    if (state !== "waiting") return;
    const t = setInterval(load, POLL_MS);
    return () => clearInterval(t);
  }, [state, load]);

  const start = () => {
    setError(null);
    postJSON("/api/console/account/login", { email: email.trim() || null })
      .then(() => { setAsking(false); setEmail(""); return load(); })
      .catch((e) => setError(e.message));
  };
  const cancel = () => postJSON("/api/console/account/login/cancel", {}).then(load);

  const a = data?.account;
  const failed = state === "failed" ? data.login.error : null;
  const note = error || failed || a?.error;
  return (
    <>
      <Row label={!data ? "Checking…" : a?.logged_in ? `Signed in as ${a.email || "…"}` : "Not signed in"}
        hint={a?.logged_in ? [PLAN[a.plan] || a.plan, a.expires_at && `until ${fmtDay(a.expires_at)}`,
          "sign in to another account to save it above"].filter(Boolean).join(" · ") : undefined}>
        {state === "waiting" ? <button className="pbtn" onClick={cancel}>Cancel</button>
          : !asking && <button className="pbtn" disabled={!data} onClick={() => setAsking(true)}>
              {a?.logged_in ? "Add account" : "Sign in"}
            </button>}
      </Row>
      {state === "waiting" && <p className="set-note">Waiting on the browser. Finish signing in there.</p>}
      {state === "done" && <p className="set-note good">Signed in and saved. Idle tabs reconnect onto it; in auto, the rules then pick by priority.</p>}
      {note && <p className="set-note bad">{note}</p>}
      {asking && (
        <div className="set-ask">
          <p>This is the login for all of Claude Code on this Mac, your terminal included. The account you're on now stays saved, so you can switch back in one click.</p>
          <div className="set-ask-row">
            <input type="email" value={email} placeholder="Email, to fill in the sign-in page (optional)"
              aria-label="Email for the sign-in page" onChange={(e) => setEmail(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") start(); }} autoFocus />
            <button className="pbtn go" onClick={start}>Continue in browser</button>
            <button className="pbtn" onClick={() => { setAsking(false); setError(null); }}>Cancel</button>
          </div>
        </div>
      )}
    </>
  );
}

function ClaudeCode() {
  const { data, setData: setCli, error: readError } = useWidgetData("/api/console/cli");
  const cli = readError ? {} : data;
  const [updating, setUpdating] = useState(false);
  const [error, setError] = useState(null);
  const update = () => {
    setUpdating(true); setError(null);
    postJSON("/api/console/cli/update", {})
      .then((r) => { setCli(r); if (!r.ok) setError(r.output || "The update failed."); })
      .catch((e) => setError(e.message))
      .finally(() => setUpdating(false));
  };
  return (
    <>
      <Row label="Claude Code" hint={cli?.installed ? `${cli.installed} · ${cli.channel}` : "Not found"}>
        {cli?.update_available
          ? <button className="pbtn go" disabled={updating} onClick={update}>
              {updating ? "Updating…" : `Update to ${cli.latest}`}
            </button>
          : cli?.installed && <span className="set-value">Up to date</span>}
      </Row>
      {error && <p className="set-note bad">{error}</p>}
    </>
  );
}

const MEETING_MODES = [["auto", "Auto", null], ["on", "On", true], ["off", "Off", false]];

function KestrelBrowser() {
  const { data, setData, error, setError, reload } = useWidgetData("/api/browser");
  useVisiblePoll(reload, 4000);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const act = (path, body) => {
    setBusy(true); setError(null);
    postJSON(path, body).then(setData).catch((e) => setError(e.message)).finally(() => setBusy(false));
  };
  const open = data?.open;
  return (
    <div className="kestrel-browser">
      <h4 className="set-sub">Kestrel&apos;s browser</h4>
      <Row label={open ? "Open" : "Closed"}
        hint={open ? `On ${data.url || "a blank page"}` : "Its own Chrome window and profile, separate from your everyday Chrome"}>
        <button className="pbtn go" disabled={busy} onClick={() => act("/api/browser/open", { url: url.trim() || null })}>
          {open ? "Bring forward" : "Open"}
        </button>
        {open && <button className="pbtn" disabled={busy} onClick={() => act("/api/browser/close", {})}>Close</button>}
      </Row>
      <div className="set-ask-row kb-url">
        <input type="url" className="set-input" value={url} placeholder="Optional address, e.g. gradescope.com"
          aria-label="Address to open in Kestrel's browser" onChange={(e) => setUrl(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") act("/api/browser/open", { url: url.trim() || null }); }} />
      </div>
      <p className="set-note">
        Sign in to a site here once (Gradescope, Brightspace) and Kestrel&apos;s saved browser flows and
        grade reads stay signed in. It doesn&apos;t share logins or cookies with your everyday Chrome.
      </p>
      {error && <p className="set-note bad">{error}</p>}
    </div>
  );
}

function Voice() {
  const { data, setData, error, setError } = useWidgetData("/api/voice/status");
  const set = (on) => postJSON("/api/voice/mic", { on })
    .then(() => fetchJSON("/api/voice/status")).then((d) => { setData(d); broadcastRefresh("voice"); })
    .catch((e) => setError(e.message));
  const on = data?.mic !== false;
  return (
    <>
      <Row label="Microphone" hint={on
        ? "Wake word, push-to-talk (⌃⇧Space) and dictation. Audio is transcribed on this Mac."
        : "Off: Kestrel never opens the mic, and its controls are hidden. Reading aloud still works."}>
        <div className="set-seg" role="radiogroup" aria-label="Microphone">
          <button role="radio" aria-checked={on} className={on ? "on" : ""} disabled={!data}
            onClick={() => !on && set(true)}>On</button>
          <button role="radio" aria-checked={!on} className={!on ? "on" : ""} disabled={!data}
            onClick={() => on && set(false)}>Off</button>
        </div>
      </Row>
      {error && <p className="set-note bad">{error}</p>}
    </>
  );
}

function Music() {
  const { data, setData, error, setError } = useWidgetData("/api/spotify/lockin");
  const [focus, setFocus] = useState(null);
  const save = (body) => postJSON("/api/spotify/lockin", body, "PUT").then(setData).catch((e) => setError(e.message));
  const on = !!data?.on;
  const typed = focus ?? data?.focus ?? "";
  const last = data?.last;
  return (
    <>
      <Row label={`Start music when a ${data?.calendar || "Lock In"} event begins`}
        hint={on ? `Plays the focus playlist in the event's first minutes, unless something is already playing.${last
          ? ` Last: ${last.event || "an event"} at ${new Date(last.at).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}. ${last.result}` : ""}`
          : "Off: Kestrel never starts Spotify on its own."}>
        <div className="set-seg" role="radiogroup" aria-label="Lock In music">
          <button role="radio" aria-checked={on} className={on ? "on" : ""} disabled={!data}
            onClick={() => !on && save({ on: true })}>On</button>
          <button role="radio" aria-checked={!on} className={!on ? "on" : ""} disabled={!data}
            onClick={() => on && save({ on: false })}>Off</button>
        </div>
      </Row>
      <Row label="Focus playlist" hint={`A Spotify playlist link, or words to search for (empty: "${data?.focus_default || "deep focus"}")`}>
        <input className="set-input" aria-label="Focus playlist" value={typed} disabled={!data}
          placeholder={data?.focus_default || "deep focus"} onChange={(e) => setFocus(e.target.value)}
          onBlur={() => { if (focus !== null && focus !== data?.focus) save({ focus }).then(() => setFocus(null)); }} />
      </Row>
      {error && <p className="set-note bad">{error}</p>}
    </>
  );
}

function Sounds() {
  const [prefs, setPrefs] = useState(soundPrefs);
  const { data: meeting, setData: setMeeting } = useWidgetData("/api/attention/meeting");
  const toggle = (k) => { setSoundPref(k, !prefs[k]); setPrefs(soundPrefs()); };
  return (
    <>
      {CUES.map(([k, label, hint]) => (
        <Row key={k} label={label} hint={`A tone when ${hint}, only while Kestrel isn't in front`}>
          <button className="pbtn ghost" onClick={() => play(k)}>Play</button>
          <div className="set-seg" role="radiogroup" aria-label={`${label} sound`}>
            <button role="radio" aria-checked={prefs[k]} className={prefs[k] ? "on" : ""} onClick={() => !prefs[k] && toggle(k)}>On</button>
            <button role="radio" aria-checked={!prefs[k]} className={!prefs[k] ? "on" : ""} onClick={() => prefs[k] && toggle(k)}>Off</button>
          </div>
        </Row>
      ))}
      <Row label="Meeting mode" hint={meeting?.on
        ? `On now${meeting.why ? `: ${meeting.why}` : ""}. Sounds are off and banners hide what they say.`
        : "Auto turns on during a Zoom meeting or a screen recording: sounds go quiet and banners hide their text"}>
        <div className="set-seg" role="radiogroup" aria-label="Meeting mode">
          {MEETING_MODES.map(([mode, label, on]) => (
            <button key={mode} role="radio" aria-checked={meeting?.mode === mode} className={meeting?.mode === mode ? "on" : ""}
              onClick={() => postJSON("/api/attention/meeting", { on }).then(setMeeting)}>{label}</button>
          ))}
        </div>
      </Row>
    </>
  );
}

function Stored({ storageKey, fallback, options }) {
  const [value, setValue] = useState(() => localStorage.getItem(storageKey) || fallback);
  const known = options.some(([v]) => v === value);
  return (
    <select className="set-select" value={value} onChange={(e) => {
      setValue(e.target.value);
      localStorage.setItem(storageKey, e.target.value);
    }}>
      {/* A choice made elsewhere, like "never ask", shows as what it is. */}
      {!known && <option value={value} disabled>{value === "bypass" ? "never ask" : value}</option>}
      {options.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
    </select>
  );
}

export default function SettingsSheet({ onOpen }) {
  const [theme, setTheme] = useState(themeChoice);
  const [sec, setSec] = useState(() => {
    const kept = localStorage.getItem(SECTION_KEY);
    return SECTIONS.some(([id]) => id === kept) ? kept : SECTIONS[0][0];
  });
  const pick = (id) => { setSec(id); localStorage.setItem(SECTION_KEY, id); };
  const look = useLook();
  return (
    <div className="settings">
      <nav className="set-nav" aria-label="Settings sections">
        {SECTIONS.map(([id, name, icon, tint]) => (
          <button key={id} className={`set-nav-item${sec === id ? " on" : ""}`} data-section={id}
            aria-current={sec === id ? "page" : undefined} onClick={() => pick(id)}>
            <span className="cx-room-icon" style={{ "--room": tint }}><Icon name={icon} size={12} /></span>{name}
          </button>
        ))}
      </nav>
      <div className="set-pane" key={sec}>
      {sec === "accounts" && <Section title="Claude accounts">
        <ClaudeAccounts />
        <ClaudeAccount />
        <ClaudeCode />
      </Section>}

      {sec === "models" && <Section title="Models">
        <ModelDefaults />
      </Section>}

      {sec === "providers" && <Section title="Outside models">
        <Providers />
      </Section>}

      {sec === "appearance" && <Section title="Appearance">
        <Row label="Theme">
          <div className="set-seg" role="radiogroup" aria-label="Theme">
            {SEGMENTS.map(([value, label]) => (
              <button key={value} role="radio" aria-checked={theme === value}
                className={theme === value ? "on" : ""}
                onClick={() => { setThemeChoice(value); setTheme(value); }}>{label}</button>
            ))}
          </div>
        </Row>
        <Row label="Screenshot cord" hint="Your newest Desktop screenshots by the composer: hover to fan out, click or drag to attach; drop files on it to keep them for later">
          <Stored storageKey={CORD_KEY} fallback="0" options={[["1", "On"], ["0", "Off"]]} />
        </Row>
        <Row label="Agents on the desk" hint="What a working tab looks like as it moves to what it's touching">
          <div className="set-seg" role="radiogroup" aria-label="Agent visualizer">
            {AGENT_STYLES.map((t) => (
              <button key={t.id} role="radio" aria-checked={look.agents === t.id}
                className={look.agents === t.id ? "on" : ""} title={t.question}
                onClick={() => setAxis("agents", t.id)}>{t.name}</button>
            ))}
          </div>
        </Row>
      </Section>}

      {sec === "tabs" && <Section title="Console tabs">
        <p className="set-note">Tabs already open keep what they have until they reconnect. Their model is under Models.</p>
        <Row label="Vault permissions" hint="Set “never ask” from the console bar, where it warns you">
          <Stored storageKey={modeKey("general")} fallback="auto" options={MODES} />
        </Row>
      </Section>}

      {sec === "usage" && <Section title="Usage">
        <Row label="Resume tabs automatically when the limit resets"
          hint="A tab the limit cut off carries on a minute or two after the window reopens; a tab you stopped never does">
          <Stored storageKey={AUTO_KEY} fallback="1" options={[["1", "On"], ["0", "Off"]]} />
        </Row>
        <Row label="Stats for nerds"
          hint="Time to first token, tok/s and model calls on each reply's footer, from the next reply on">
          <Stored storageKey={NERD_KEY} fallback="0" options={[["1", "On"], ["0", "Off"]]} />
        </Row>
        <Row label="Model usage" hint="Tokens and API-equivalent cost by tab, model, mode and day; who spent the 5h window">
          <button className="pbtn" onClick={() => onOpen("tokens")}>Open</button>
        </Row>
      </Section>}

      {sec === "sounds" && <Section title="Sounds & calls"><Sounds /></Section>}

      {sec === "voice" && <Section title="Voice"><Voice /></Section>}

      {sec === "music" && <Section title="Music"><Music /></Section>}

      {sec === "schedules" && <Section title="Scheduled prompts">
        <Schedules />
      </Section>}

      {sec === "phone" && <Section title="Phone">
        <PhoneAccess />
      </Section>}

      {sec === "setup" && <Section title="Setup">
        <SetupList />
        <KestrelBrowser />
      </Section>}

      {sec === "sources" && <Section title="Sources">
        <Row label="Sources" hint="Accounts, sync status and errors">
          <button className="pbtn" onClick={() => onOpen("status")}>Open</button>
        </Row>
      </Section>}
      </div>
    </div>
  );
}
