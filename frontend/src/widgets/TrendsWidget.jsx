import { fetchJSON, staleReason } from "../lib/api";
import { useWidgetData } from "../lib/refresh";
import { HAS, QUIET } from "../lib/salience";
import { lead, restLine, deltaLine, MIN_BASELINE } from "../lib/notable";
import { GLANCE } from "../lib/glance.js";
import { dayKeyLabel } from "../lib/time.js";

// health:* metrics belong to the health provider; everything else is ours (TrendsExpand uses it too).
export const trendUrl = (m, range) =>
  m.startsWith("health:")
    ? `/api/health?range=${range}&metric=${m.slice(7)}`
    : `/api/trends?range=${range}&metric=${encodeURIComponent(m)}`;

// The Trends tile is energy (0-100 from sleep, resting HR, HRV); health owns the raw metrics.
// Design: DESIGN.md → Sheets are written to the subject, not the provider.
const METRIC = "energy";

// Energy is a 0-100 score, so a point is a point across the whole range and a
// flat floor is meaningful. Twelve is about a night's worth of sleep debt.
const CARD_METRICS = [
  { key: METRIC, label: "Energy", worse: "down", floor: 12,
    fmt: (v) => `${Math.round(v)}` },
];

export function useTrendsCard() {
  // This month is the only anchored window long enough, but on the 3rd it's 3 days: if it can't
  // reach MIN_BASELINE, prepend last month. Spans resolve server-side (db.day_key()), never off the wall clock.
  const { data: loaded, error, reload, busy: refreshing } = useWidgetData(async () => {
    const cur = await fetchJSON(trendUrl(METRIC, "this-month"));
    let data = cur.data;
    let stales = [cur];
    if (data.filter((p) => p.value != null).length < MIN_BASELINE + 1) {
      const prev = await fetchJSON(trendUrl(METRIC, "last-month"));
      data = [...prev.data, ...data];
      stales = [prev, cur];
    }
    return { series: data, stale: staleReason(...stales) };
  });
  const series = loaded?.series ?? null;
  const stale = loaded?.stale ?? null;

  // The last valued point is today's reading; later days are gaps, not zeros.
  const pts = (series || []).filter((p) => p.value != null);
  const latest = pts.length ? pts[pts.length - 1] : null;
  const readings = latest
    ? CARD_METRICS.map((m) => ({ ...m, day: latest.day, value: latest.value, series }))
    : [];
  const hit = latest ? lead(readings) : null;
  const rest = restLine(readings);

  // Energy derives from Health's data, so a lapsed Google login is why it's stale, said once.
  const { data: conn } = useWidgetData("/api/status/connection/health");
  const lapsed = conn?.state && conn.state !== "ok" && conn.action ? conn : null;

  const level = !series ? null : hit ? HAS : QUIET;
  const summary = rest || (lapsed ? "waiting on Health's sign-in" : "no series this month");

  return { series, stale, error, reload, refreshing, latest, readings, hit, level, summary, lapsed };
}

GLANCE.trends = ({ series, latest, hit, lapsed }) => {
  if (!series) return null;
  const sub = lapsed ? "Health sign-in expired; Reconnect in the sheet" : "from sleep, resting HR and HRV";
  if (!latest) return { big: null, unit: lapsed ? "Waiting on Health" : "No energy score yet", line: lapsed?.detail || "", sub: "" };
  return { big: `${Math.round(latest.value)}`, unit: `energy · ${dayKeyLabel(latest.day, false)}`,
           line: hit ? deltaLine(hit) : "a usual day for you", sub };
};
