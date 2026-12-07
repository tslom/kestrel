import { useWidgetData } from "../lib/refresh";
import { NEEDS, HAS, QUIET } from "../lib/salience";
import { CLOCK } from "../lib/asks.js";
import { useVisiblePoll } from "../lib/poll";
import { fmtTime } from "../lib/time";

// The Calendar tile's data and its leave-by ask (glance in glances.js; the sheet is CalendarSheet.jsx).
// A leave-by this close is the calendar needing you; re-read leave times this often while visible.
const LEAVE_SOON_MIN = 30;
const LEAVE_POLL_MS = 3 * 60 * 1000;

export function useCalendarCard() {
  const view = "today";
  const label = "today";
  const { data: payload, error, reload, busy: refreshing } = useWidgetData("/api/calendar?range=today", "calendar");

  // Leave-by times: a clock, so polled; the backend caches Routes lookups 5 minutes (the glance strip asks too).
  const { data: leave, reload: reloadLeave } = useWidgetData("/api/leave", "calendar");
  useVisiblePoll(reloadLeave, LEAVE_POLL_MS);

  const events = payload?.data || [];
  const zone = events.find((ev) => ev.tz)?.tz;
  const ahead = events.some((ev) => ev.all_day || new Date(ev.end) > new Date());
  // A leave-by inside LEAVE_SOON_MIN (or past, event not started: late) is the one clock-tier item.
  const now = Date.now();
  const leaving = (leave?.data || [])
    .filter((r) => r.leave_by && new Date(r.start).getTime() > now
      && new Date(r.leave_by).getTime() - now <= LEAVE_SOON_MIN * 60000)
    .sort((a, b) => new Date(a.leave_by) - new Date(b.leave_by))[0] || null;
  // All-day events are never "earlier": they cover the part still to come.
  const left = events.filter((ev) => ev.all_day || new Date(ev.end) > new Date());
  const upcoming = left;
  const past = events.filter((ev) => !left.includes(ev));
  const next = left.find((ev) => !ev.all_day) || left[0];
  // Folded summary: the next thing on the day; a meeting in progress says "till <end>", not its start.
  const running = next && !next.all_day && new Date(next.start) <= new Date();
  const level = !payload ? null : leaving ? NEEDS : ahead && events.length ? HAS : QUIET;
  const summary = (leaving ? `leave by ${fmtTime(leaving.leave_by)} · ` : "")
    + (events.length === 0 ? `no events ${label}`
      : !next ? `${events.length} done, nothing left`
      : `${next.all_day ? "all-day" : running ? `till ${fmtTime(next.end)}`
          : fmtTime(next.start)} ${next.summary}`
        + (left.length > 1 ? ` · +${left.length - 1}` : ""));

  // `clock`: "later" offers minutes, since tomorrow is no answer to a leave-by.
  const mins = leaving ? Math.round((new Date(leaving.leave_by).getTime() - now) / 60000) : 0;
  const asks = leaving ? [{
    id: `calendar:leave:${leaving.event_id || leaving.start}`, card: "calendar",
    tier: CLOCK, kind: mins <= 15 ? "late" : "", clock: true,
    title: `Leave by ${fmtTime(leaving.leave_by)} for ${leaving.event}`,
    why: [leaving.location, leaving.drive_min != null && `${leaving.drive_min} min drive`,
          mins > 0 ? `in ${mins} min` : `${-mins} min late`].filter(Boolean).join(" · "),
    acts: [{ label: "Open", open: true }],
  }] : [];

  return { view, payload, error, reload, refreshing,
           label, events, zone, upcoming, past, level, summary, asks };
}
