import { useState } from "react";
import { postJSON } from "../lib/api";
import { useWidgetData } from "../lib/refresh";
import { HAS, NEEDS, QUIET } from "../lib/salience";
import { OWED, age } from "../lib/asks.js";
import { GLANCE } from "../lib/glance.js";
import WidgetError from "../ui/WidgetError.jsx";
import Icon from "../ui/icons.jsx";
import { dragPin } from "../lib/drag.js";

// Handled for you: what the backend filed on its own (app/activity.py), applied first and reviewed here.
// What needs a decision leads, as buttons; the rest is grouped and undoable. Design: DESIGN.md → Handled for you.

const FILE_AS = { watch: "Watch", note: "Note", task: "Task", event: "Event", list_item: "List", food: "Food" };
const DONE_VERB = { task: "Made a task", note: "Saved a note", event: "Added an event", list_item: "Added to a list",
                    food: "Logged food" };
const SOURCE = { selftext: "a text to yourself", finance: "a bill", travel: "a flight" };
const LEAD = /^(Saved a note:|New task:|Kept as is\s*—|Kept as is$|Kept\s*—)\s*/;
const SITES = { "instagram.com": "Instagram", "youtube.com": "YouTube", "youtu.be": "YouTube", "tiktok.com": "TikTok",
                "x.com": "X", "twitter.com": "X", "reddit.com": "Reddit" };
const SHAPES = { reel: "reel", reels: "reel", p: "post", shorts: "short", watch: "video", status: "post", comments: "thread" };
const BURST_MS = 15 * 60 * 1000;

/** A row's name: what was sent (an "Instagram reel"), else what was made of it. */
export function titleOf(it) {
  const text = (it.origin_text?.text || "").trim();
  const m = text.match(/^https?:\/\/(?:www\.|m\.)?([^/\s]+)\/?([\w-]*)/);
  if (m && text.split(/\s+/).length === 1) {
    const link = `${SITES[m[1]] || m[1]} ${SHAPES[m[2]] || "link"}`;
    return it.kind === "keep" || !DONE_VERB[it.kind] ? link : `${DONE_VERB[it.kind]}: ${link}`;
  }
  if (it.kind === "keep") return text ? `“${text.length > 60 ? `${text.slice(0, 60)}…` : text}”` : "A text to yourself";
  const what = (it.summary || "").replace(LEAD, "");
  return DONE_VERB[it.kind] && !/^(Added|Made|Saved|Logged)/.test(what) ? `${DONE_VERB[it.kind]}: ${what}` : what;
}

// The model's reason, first sentence only: nine copies of "A bare Instagram reel link with no caption…" was the card.
const reasonOf = (it) => {
  const s = (it.summary || "").replace(LEAD, "").split(/(?<=[.!?])\s/)[0];
  return s.length > 90 ? `${s.slice(0, 88)}…` : s;
};

/** Consecutive keeps with one title, close in time, become one row. */
function bursts(items) {
  const out = [];
  for (const it of items) {
    const last = out[out.length - 1];
    const t = titleOf(it);
    if (last && last.title === t && Math.abs(new Date(last.items[0].at) - new Date(it.at)) < BURST_MS) last.items.push(it);
    else out.push({ title: t, items: [it] });
  }
  return out;
}

export function useActivityCard() {
  const { data, error, setError, reload, busy } = useWidgetData("/api/activity");

  const items = data?.items ?? [];
  const unseen = items.filter((i) => i.unseen);
  const newest = items.length ? items[0].id : 0;
  const look = unseen.filter((i) => i.kind === "keep" && !i.undone_at);

  function seen() {
    return postJSON("/api/activity/seen", { through: newest }).then(reload);
  }

  // "Needs you" only while unseen: they already happened, so seen ones are history.
  const day = Date.now() - 24 * 3600 * 1000;
  const level = !data ? null : unseen.length ? NEEDS
    : items.some((i) => new Date(i.at).getTime() > day) ? HAS : QUIET;
  const n = unseen.length;
  const summary = !data ? ""
    : n ? `${n} new${look.length ? ` · ${look.length} to look at` : ""}`
    : items.length ? `${items.length} handled this week, all seen`
    : "nothing handled on its own";

  const asks = n ? [{
    id: `activity:${newest}`, card: "activity", tier: OWED, kind: "",
    title: look.length ? `${look.length} kept for you to look at` : `${n} handled for you`,
    why: `${bursts(unseen).slice(0, 2).map((b) => (b.items.length > 1 ? `${b.items.length} × ${b.title}` : b.title)).join(" · ")}`
      + ` · ${age(unseen[n - 1].at)} ago`,
    acts: [{ label: "Review", open: true }, { label: "Looks fine", run: seen }],
  }] : [];

  return { data, error, setError, reload, busy, items, unseen, look, seen, level, summary, asks };
}

GLANCE.activity = ({ data, unseen, look, items }) => {
  if (!data) return null;
  const counts = {};
  for (const i of items) counts[i.kind] = (counts[i.kind] || 0) + 1;
  const line = Object.entries(counts).sort((a, b) => b[1] - a[1])
    .map(([k, v]) => `${v} ${k === "keep" ? "kept" : (FILE_AS[k] || k).toLowerCase()}${v > 1 && k !== "keep" ? "s" : ""}`).join(" · ");
  if (look.length) return { big: String(look.length), unit: "to look at", line };
  if (unseen.length) return { big: String(unseen.length), unit: "new", line };
  return { big: String(items.length), unit: "handled this week", line };
};

function Thumb({ f }) {
  const [broken, setBroken] = useState(false);
  const url = `/api/attachments/${f.id}/file`;
  // Messages HEIC comes back as JPEG (routes/attachments.py); a file that won't load becomes its name.
  if (broken || !/^image\//.test(f.mime || "")) {
    return <a className="act-file" href={url} target="_blank" rel="noopener noreferrer">{f.filename || "file"}</a>;
  }
  return (
    <a className="act-thumb" href={url} target="_blank" rel="noopener noreferrer" title={f.filename}>
      <img src={url} alt="" loading="lazy" onError={() => setBroken(true)} />
    </a>
  );
}

function siteMark(title) {
  const site = Object.values(SITES).find((s) => title.startsWith(s));
  return site ? site[0] : "✉";
}

// One decision row: what was sent, why it was kept, and the kinds it could be filed as.
function KeepRow({ group, reload }) {
  const [working, setWorking] = useState(false);
  const [more, setMore] = useState(false);
  const [err, setErr] = useState(null);
  const [first] = group.items;
  const kinds = first.redo_kinds || [];
  const shown = more ? kinds : kinds.filter((k) => ["watch", "note", "task"].includes(k));
  const fileAs = (k) => {
    setWorking(true);
    setErr(null);
    Promise.all(group.items.map((it) => postJSON(`/api/activity/${it.id}/redo`, { kind: k })))
      .then(reload).catch((e) => setErr(e.message)).finally(() => setWorking(false));
  };
  const files = group.items.flatMap((it) => it.origin_text?.files || []);
  const n = group.items.length;
  return (
    <li className="hfy-row" {...dragPin(`kept · ${group.title}`, group.items)}>
      <span className="hfy-mark" aria-hidden="true">{siteMark(group.title)}</span>
      <div className="hfy-text">
        <span className="hfy-title" title={first.origin_text?.text}>{n > 1 ? `${n} × ${group.title}` : group.title}</span>
        <span className="hfy-why" title={first.summary}>{n > 1 ? "sent in a row" : reasonOf(first)} · {age(first.at)}</span>
        {files.length > 0 && <span className="hfy-files">{files.slice(0, 3).map((f) => <Thumb key={f.id} f={f} />)}</span>}
        {err && <span className="act-err">{err}</span>}
      </div>
      <span className="hfy-acts">
        {shown.map((k) => <button key={k} className="pbtn" disabled={working} onClick={() => fileAs(k)}
          title={n > 1 ? `File all ${n} as ${FILE_AS[k]}` : `File as ${FILE_AS[k]}`}>{FILE_AS[k]}</button>)}
        {!more && kinds.length > shown.length && <button className="pbtn ghost" onClick={() => setMore(true)}>More</button>}
      </span>
    </li>
  );
}

function DoneRow({ it, reload }) {
  const [working, setWorking] = useState(false);
  const undone = Boolean(it.undone_at);
  return (
    <li className={`hfy-row done${undone ? " undone" : ""}`} {...dragPin(`change · ${it.summary}`, it)}>
      <span className={`hfy-mark kind-${it.kind}`} aria-hidden="true"><Icon name={it.kind === "task" ? "listCheck" : "check"} size={12} /></span>
      <div className="hfy-text">
        <span className="hfy-title" title={it.summary}>{titleOf(it)}</span>
        <span className="hfy-why">{undone ? "undone" : `from ${SOURCE[it.source] || it.source}`} · {age(it.at)}</span>
      </div>
      {it.undoable && !undone && (
        <button className="pbtn ghost" disabled={working} onClick={() => {
          setWorking(true);
          postJSON(`/api/activity/${it.id}/undo`).then(reload).finally(() => setWorking(false));
        }}>{working ? "…" : "Undo"}</button>
      )}
    </li>
  );
}

export default function ActivityWidget({ card }) {
  const { data, error, reload, items, unseen, look, seen } = card;
  const [earlier, setEarlier] = useState(false);
  const done = items.filter((i) => i.kind !== "keep");
  const keptBefore = items.filter((i) => i.kind === "keep" && !look.includes(i));
  return (
    <section className="widget handled" {...dragPin("Handled for you", items)}>
      <header className="hfy-head">
        <p>{items.length ? `${items.length} handled this week${unseen.length ? `, ${unseen.length} new` : ""}` : ""}</p>
        <button className="pbtn" disabled={!unseen.length} onClick={seen} title="Mark everything here as seen">Looks fine</button>
      </header>
      {error && <WidgetError error={error} />}
      {!data && !error && <><div className="skel" /><div className="skel w60" /></>}
      {data && items.length === 0 && (
        <p className="widget-empty">Nothing yet. Texts to yourself, bill tasks and flight check-ins land here when filed, each with an undo.</p>
      )}
      {look.length > 0 && (
        <>
          <h3 className="hfy-group you">Kept for you · {look.length}</h3>
          <ul className="hfy-list">{bursts(look).map((g) => <KeepRow key={g.items[0].id} group={g} reload={reload} />)}</ul>
          <p className="hfy-foot">Not sure what these were for. File one and it becomes that; the full reason is on hover.</p>
        </>
      )}
      {done.length > 0 && (
        <>
          <h3 className="hfy-group">Done for you · {done.length}</h3>
          <ul className="hfy-list">{done.map((it) => <DoneRow key={it.id} it={it} reload={reload} />)}</ul>
        </>
      )}
      {keptBefore.length > 0 && (
        <>
          <button className="hfy-group hfy-fold" aria-expanded={earlier} onClick={() => setEarlier((v) => !v)}>
            Kept earlier · {keptBefore.length} <Icon name={earlier ? "chevronDown" : "chevronRight"} size={11} /></button>
          {earlier && <ul className="hfy-list">{bursts(keptBefore).map((g) => <KeepRow key={g.items[0].id} group={g} reload={reload} />)}</ul>}
        </>
      )}
    </section>
  );
}
