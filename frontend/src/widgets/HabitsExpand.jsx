import { useState } from "react";
import { fetchJSON, postJSON } from "../lib/api";
import { broadcastRefresh, useWidgetData } from "../lib/refresh";
import { offerUndo } from "../lib/undo.js";
import Icon from "../ui/icons.jsx";
import { dragPin } from "../lib/drag.js";
import { dayDate } from "../lib/time";

// Habits: a row per habit, done days joined into one capsule, a missed day a quiet dot, today's cell the
// tap target. Design: DESIGN.md → `frontend/src/widgets/HabitsExpand.jsx`. Day keys are the server's (4am rollover).
const WEEKDAY = ["S", "M", "T", "W", "T", "F", "S"];
const SPANS = [[7, "Week"], [28, "4 weeks"]];
const changed = () => broadcastRefresh("habits");

/** done / miss / na, plus whether a done day joins the one before (s) or after (e) it. */
function cells(h) {
  const st = h.days.map((d) => (d.value > 0 ? "done" : d.day < h.created_day ? "na" : "miss"));
  return h.days.map((d, i) => ({
    ...d, st: st[i],
    start: st[i] === "done" && st[i - 1] !== "done",
    end: st[i] === "done" && st[i + 1] !== "done",
  }));
}

function HabitRow({ h, today, cols, onToggle, onRename, onArchive, onDelete }) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(h.name);
  const commit = () => {
    const n = name.trim();
    setEditing(false);
    if (n && n !== h.name) onRename(h, n); else setName(h.name);
  };
  return (
    <div className="hb-row" role="row" style={{ gridTemplateColumns: cols }} {...dragPin(`habit · ${h.name}`, h)}>
      <span className="hb-name" role="rowheader">
        {editing
          ? <input autoFocus value={name} onChange={(e) => setName(e.target.value)} onBlur={commit}
              onKeyDown={(e) => { if (e.key === "Enter") commit(); if (e.key === "Escape") { setName(h.name); setEditing(false); } }} />
          : <button className="hb-rename" title="Rename" onClick={() => setEditing(true)}>{h.name}</button>}
      </span>
      {cells(h).map((c) => (
        <button key={c.day} role="gridcell" disabled={c.st === "na"}
          className={`hb-cell ${c.st}${c.start ? " s" : ""}${c.end ? " e" : ""}${c.day === today ? " today" : ""}`}
          aria-label={`${h.name}, ${c.day}${c.day === today ? " (today)" : ""}: ${c.st === "done" ? "done" : "not done"}`}
          title={c.st === "done" ? "Done · click to undo" : "Click to mark done"}
          onClick={() => onToggle(h, c.day, c.value > 0 ? 0 : 1)}><i aria-hidden="true" /></button>
      ))}
      <span className={`hb-streak${h.streak >= 7 ? " hot" : ""}`}>{h.streak > 0 ? `${h.streak} day${h.streak > 1 ? "s" : ""}` : "—"}</span>
      <span className="hb-acts">
        <button className="pin-mini" title="Archive (keeps history)" onClick={() => onArchive(h)}><Icon name="close" /></button>
        <button className="pin-mini" title="Delete with its history" onClick={() => onDelete(h)}><Icon name="trash" /></button>
      </span>
    </div>
  );
}

// Keyed by span, so a new span is a fresh load (useWidgetData reads its URL once per mount).
export default function HabitsExpand({ onPin }) {
  const [days, setDays] = useState(7);
  return <HabitsBody key={days} days={days} setDays={setDays} onPin={onPin} />;
}

function HabitsBody({ days, setDays, onPin }) {
  const { data, error, setError, reload } = useWidgetData(`/api/habits/history?days=${days}`, "habits");
  const [newName, setNewName] = useState("");
  const fail = (e) => setError(e.message);

  // Undoable: the inverse is the same check-in with the old value.
  const toggle = (h, day, value) => {
    const put = (v) => postJSON(`/api/habits/${h.id}/checkin`, { day, value: v }).then(() => { changed(); reload(); });
    put(value).then(() => offerUndo({
      label: `${value > 0 ? "Checked off" : "Unchecked"} ${h.name}${day === data?.today ? "" : ` on ${day}`}`,
      undo: () => put(value > 0 ? 0 : 1),
    })).catch(fail);
  };
  const rename = (h, name) => postJSON(`/api/habits/${h.id}`, { name }, "PATCH").then(reload).catch(fail);
  const archive = (h) => {
    if (!window.confirm(`Archive "${h.name}"? Its history is kept, but it leaves the tracker.`)) return;
    postJSON(`/api/habits/${h.id}`, { archived: true }, "PATCH").then(() => { changed(); reload(); }).catch(fail);
  };
  // The streak is in the question; archive is named as the non-destructive option.
  const remove = (h) => {
    const run = h.streak > 0 ? ` and its ${h.streak}-day streak` : "";
    if (!window.confirm(`Delete "${h.name}"${run}? This erases its check-in history for good. Archive keeps the history instead.`)) return;
    fetchJSON(`/api/habits/${h.id}`, { method: "DELETE" }).then(() => { changed(); reload(); }).catch(fail);
  };
  const add = (e) => {
    e.preventDefault();
    const name = newName.trim();
    if (!name) return;
    setNewName("");
    postJSON("/api/habits", { name }).then(() => { changed(); reload(); }).catch((err) => { setNewName(name); fail(err); });
  };

  const span = data?.span || [];
  const cols = `minmax(120px, 190px) repeat(${span.length || 7}, minmax(0, 1fr)) 72px 52px`;
  const done = data ? data.habits.filter((h) => (h.days[h.days.length - 1]?.value || 0) > 0).length : 0;
  return (
    <div className="habits" {...dragPin("habits", data)}>
      <header className="sheet-head">
        <span className="hb-sum">{data ? `${done} of ${data.habits.length} today` : ""}</span>
        <span className="grow" />
        <span className="seg" role="tablist">
          {SPANS.map(([n, label]) => <button key={n} role="tab" aria-selected={days === n} className={days === n ? "on" : undefined}
            onClick={() => setDays(n)}>{label}</button>)}
        </span>
        <button className="pin" disabled={!data} onClick={() => onPin("habits", data)} title="Attach to your next console message">
          <Icon name="pin" /> pin</button>
      </header>
      {error && <p className="widget-error">{error}</p>}
      {!data && !error && <p className="widget-empty">Loading…</p>}
      {data && data.habits.length === 0 && <p className="widget-empty">No habits yet. Add one below (Exercise, Read…).</p>}
      {data && data.habits.length > 0 && (
        <div className={`hb-grid${span.length > 7 ? " wide" : ""}`} role="grid" aria-label="Habits by day">
          <div className="hb-row hb-days" role="row" style={{ gridTemplateColumns: cols }}>
            <span />
            {span.map((day) => (
              <span key={day} role="columnheader" className={`hb-day${day === data.today ? " today" : ""}`}>
                {span.length > 7 ? Number(day.slice(8)) : `${WEEKDAY[dayDate(day).getDay()]} ${Number(day.slice(8))}`}
              </span>
            ))}
            <span /><span />
          </div>
          {data.habits.map((h) => <HabitRow key={h.id} h={h} today={data.today} cols={cols}
            onToggle={toggle} onRename={rename} onArchive={archive} onDelete={remove} />)}
        </div>
      )}
      {data && (
        <form className="habit-add" onSubmit={add}>
          <input value={newName} placeholder="Add a habit…" aria-label="New habit" onChange={(e) => setNewName(e.target.value)} />
          <button type="submit" className="pbtn" disabled={!newName.trim()}>Add</button>
        </form>
      )}
    </div>
  );
}
