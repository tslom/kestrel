import { postJSON } from "../lib/api";
import { broadcastRefresh, useWidgetData } from "../lib/refresh";
import { NEEDS, HAS, QUIET } from "../lib/salience";
import { CLOCK, OWED, age } from "../lib/asks.js";
import { offerUndo } from "../lib/undo.js";
import { fmtTime, shortDay } from "../lib/time.js";

// The Tasks tile's data and asks (TASKS_PLAN.md: overdue, then due today, then a capped pick); the sheet is
// TasksExpand.jsx, which took the card's quick-add.

// The "tasks" topic, not a local reload: the glance strip's open count answers to it too.
const changed = () => broadcastRefresh("tasks");

export function useTasksCard() {
  const { data, error, setError, reload, busy: refreshing } =
    useWidgetData("/api/tasks/today", "tasks");

  // Done at once, undoable for the toast's 8s: undo reopens it (and the
  // subtasks the close swept up, db.set_task_status).
  function complete(t) {
    return postJSON(`/api/tasks/${t.id}/status`, { status: "done" })
      .then(() => {
        changed();
        offerUndo({
          label: `Checked off “${t.title}”`, askId: `task:${t.id}`,
          undo: () => postJSON(`/api/tasks/${t.id}/status`, { status: "open" }).then(changed),
        });
      })
      .catch((e) => setError(e.message));
  }

  const shown = data ? data.overdue.length + data.due_today.length + data.available.length : 0;
  const more = data ? Math.max(0, data.counts.open - shown) : 0;
  const stale = data ? data.waiting_stale : [];
  const dated = data ? data.overdue.length + data.due_today.length : 0;

  // Dated work is the demand; the available pick isn't owed today.
  const level = !data ? null : dated > 0 ? NEEDS : shown > 0 || stale.length > 0 ? HAS : QUIET;
  const summary = !data ? "the board is clear"
    : dated > 0
      ? [data.overdue.length && `${data.overdue.length} overdue`,
         data.due_today.length && `${data.due_today.length} due today`,
         `${data.counts.open} open`].filter(Boolean).join(" · ")
    : shown > 0 ? `${data.counts.open} open, none dated`
    : stale.length > 0 ? `${stale.length} waiting on someone`
    : "the board is clear";

  // Overdue is a clock; due today only with a time (a bare date has all day).
  const checkOff = (t) => ({ label: "Check off", style: "go", run: () => complete(t) });
  const asks = !data ? [] : [
    ...data.overdue.map((t) => {
      // A deadline that passed today is hours late, not "0 d" (elapsed time, so the browser clock is fine).
      const late = t.days_late;
      const why = late > 0 ? `due ${shortDay(t.due)} · ${late} d overdue`
        : t.due_time ? `due ${fmtTime(`T${t.due_time}`)} · ${age(`${t.due}T${t.due_time}`)} overdue`
        : "due today";
      return { id: `task:${t.id}`, card: "tasks", tier: CLOCK, kind: "late", title: t.title,
               why, acts: [checkOff(t)] };
    }),
    ...data.due_today.map((t) => ({
      id: `task:${t.id}`, card: "tasks", tier: t.due_time ? CLOCK : OWED, kind: "",
      title: t.title, why: t.due_time ? `due today at ${fmtTime(`T${t.due_time}`)}` : "due today",
      acts: [checkOff(t)] })),
  ];

  return { data, error, setError, reload, refreshing, complete,
           shown, more, stale, level, summary, asks };
}
