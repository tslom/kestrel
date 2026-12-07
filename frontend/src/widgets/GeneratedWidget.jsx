import { useState } from "react";
import { postJSON } from "../lib/api";
import { useWidgetData } from "../lib/refresh";
import { HAS, QUIET } from "../lib/salience";
import { GLANCE } from "../lib/glance.js";
import WidgetError from "../ui/WidgetError.jsx";
import Icon from "../ui/icons.jsx";
import VaultLink from "../ui/VaultLink.jsx";
import { dragPin } from "../lib/drag.js";
import { fmtDay } from "../lib/time";

// Generated inbox: notes the console wrote to 06-Generated, by folder, each with its folder named when the
// file name says nothing ("SKILL", "README"). Design: DESIGN.md → Tiles.
const GENERIC = /^(skill|readme|index|notes?|draft|tracker|workflow|todo)$/i;

/** A note's name with enough context to tell it apart: the folder it sits in, when the name is generic. */
export function nameOf(n) {
  const parts = n.path.split("/");
  const parent = parts.length > 2 ? parts[parts.length - 2] : "";
  return GENERIC.test(n.title) && parent ? `${parent} · ${n.title}` : n.title;
}

// The folder under 06-Generated, or "Loose" for the top level.
const groupOf = (n) => (n.path.split("/").length > 2 ? n.path.split("/")[1] : "Loose");

export function useGeneratedCard() {
  const { data: notes, error, reload, busy: refreshing } = useWidgetData("/api/generated", "generated");

  function promote(path, curated) {
    return postJSON("/api/generated/promote", { path, curated }).then(reload);
  }

  // Notes to file are "today", not "needs you": they keep.
  const level = !notes ? null : notes.length > 0 ? HAS : QUIET;
  const summary = !notes?.length ? "inbox clear"
    : `${notes.length} note${notes.length > 1 ? "s" : ""} to file`;

  return { notes, error, reload, refreshing, promote, level, summary };
}

GLANCE.generated = ({ notes }) => {
  if (!notes) return null;
  if (!notes.length) return { big: null, unit: "Inbox clear", line: "notes the console writes land here" };
  const groups = new Set(notes.map(groupOf));
  return { big: String(notes.length), unit: "to file", line: nameOf(notes[0]),
           sub: groups.size > 1 ? [...groups].slice(0, 3).join(" · ") : "" };
};

function Group({ name, notes, promote }) {
  const [busy, setBusy] = useState(false);
  const all = () => {
    setBusy(true);
    Promise.all(notes.map((n) => promote(n.path, false))).finally(() => setBusy(false));
  };
  return (
    <>
      <h3 className="hfy-group gen-group">{name} · {notes.length}
        {notes.length > 1 && <button className="link" disabled={busy} onClick={all}
          title="Mark every note here reviewed; they stay in 06-Generated">all reviewed</button>}</h3>
      <ul className="hfy-list gen-list" {...dragPin(`generated · ${name}`, notes)}>
        {notes.map((n) => (
          <li key={n.path} className="hfy-row" {...dragPin(`note · ${n.title}`, n)}>
            <div className="hfy-text">
              <span className="hfy-title"><VaultLink target={n.path}>{nameOf(n)}</VaultLink></span>
              <span className="hfy-why" title={n.path}>{n.generated_by}{n.generated_at ? ` · ${fmtDay(n.generated_at.slice(0, 10))}` : ""}</span>
            </div>
            <span className="gen-acts">
              <button className="pbtn ghost" onClick={() => promote(n.path, false)} title="Mark reviewed, keep in 06-Generated">Keep</button>
              <button className="pbtn" onClick={() => promote(n.path, true)} title="Adopt as a curated note">
                <Icon name="star" size={11} /> Adopt</button>
            </span>
          </li>
        ))}
      </ul>
    </>
  );
}

export default function GeneratedWidget({ card }) {
  const { notes, error, promote } = card;
  const groups = new Map();
  for (const n of notes || []) {
    const g = groupOf(n);
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(n);
  }
  return (
    <section className="widget generated" {...dragPin("Unreviewed generated notes", notes)}>
      {error && <WidgetError error={error} />}
      {!notes && !error && <div className="skel w80" />}
      {notes && notes.length === 0 && (
        <p className="widget-empty">Nothing to file. Notes the console writes to 06-Generated land here.</p>
      )}
      {[...groups.entries()].map(([name, list]) => <Group key={name} name={name} notes={list} promote={promote} />)}
    </section>
  );
}
