import { useWidgetData } from "../lib/refresh";
import { HAS, QUIET } from "../lib/salience";
import { GLANCE } from "../lib/glance.js";

// The habits card is a tile (its glance below) over the Habits sheet (HabitsExpand.jsx), where days are ticked.
const doneToday = (h) => (h.days[h.days.length - 1]?.value || 0) > 0;

export function useHabitsCard() {
  // Reloads on mount, after a sync, on a rollover, on sheet close ("habits" topic).
  const { data, error } = useWidgetData("/api/habits/history?days=7", "habits");

  // Evening nudge: unchecked habits matter from 8pm; before 4am it's still "tonight" (day_key rollover).
  const hr = new Date().getHours();
  const evening = hr >= 20 || hr < 4;
  const unchecked = data ? data.habits.filter((x) => !doneToday(x)).length : 0;

  // Unchecked habits are "today", never "needs you" (routine, not a deadline).
  const level = !data ? null : unchecked === 0 ? QUIET : HAS;
  const summary = !data?.habits.length ? "no habits yet"
    : unchecked === 0 ? "all done today"
    : `${data.habits.length - unchecked} of ${data.habits.length} done`
      + (evening ? ` · ${unchecked} left tonight` : "");

  return { data, error, evening, unchecked, level, summary };
}

GLANCE.habits = ({ data, unchecked, evening }) => {
  if (!data) return null;
  if (!data.habits.length) return { big: null, unit: "No habits yet", line: "add one in the sheet" };
  const best = [...data.habits].sort((a, b) => b.streak - a.streak)[0];
  const left = data.habits.filter((h) => !doneToday(h)).map((h) => h.name);
  return {
    big: String(data.habits.length - unchecked), unit: `of ${data.habits.length} today`,
    line: best?.streak > 1 ? `${best.name} · ${best.streak}-day streak` : left.length ? `left: ${left.slice(0, 3).join(", ")}` : "all done",
    sub: evening && unchecked ? `${unchecked} left tonight` : "",
  };
};
