import { useWidgetData } from "../lib/refresh";
import { HAS, QUIET } from "../lib/salience";
import { lead, restLine } from "../lib/notable";
import { fmtDur, dayKeyLabel } from "../lib/time.js";
import { fmtKm } from "../lib/units.js";

// The Location tile's data (its glance is in glances.js; the sheet is LocationSheet.jsx). OwnTracks reports
// movement, so every number is a lower bound. Design: DESIGN.md → `app/providers/location.py`.
const CARD_METRICS = [
  { key: "km_traveled", label: "Distance", worse: null, floor: 15, fmt: fmtKm },
  { key: "places", label: "Places", worse: null, floor: 3,
    fmt: (v) => `${Math.round(v)}` },
  { key: "time_at_home_min", label: "At home", worse: null, floor: 240, fmt: fmtDur },
];

const dayLabel = (sum) => dayKeyLabel(sum.day, sum.is_today);

// Stretches that run into days: fmtDur's "40h 0m" is the wrong shape.
const fmtSpan = (min) =>
  min == null ? "" : min < 120 ? `${Math.round(min)}m` : `${Math.round(min / 60)}h`;

export function useLocationCard() {
  const { data: sum, error, reload, busy: refreshing } = useWidgetData("/api/location/summary");

  const readings = sum?.day
    ? CARD_METRICS.map((m) => ({
        ...m, day: sum.day,
        value: sum[m.key] ?? null,
        series: sum.series?.[m.key] || [],
      }))
    : [];
  const hit = sum?.day ? lead(readings) : null;
  const rest = restLine(readings);

  // An ongoing stay at home wins the fold line: it is the live fact, a past day's mileage is history.
  const level = !sum ? null : hit ? HAS : QUIET;
  const summary = !sum?.day ? "no location fixes"
    : sum.home_since ? `still home · ${fmtSpan(sum.home_for_min)}`
      : rest + (sum.is_today ? "" : ` · ${dayLabel(sum)}`);

  return { sum, error, reload, refreshing, readings, hit, level, summary };
}
