import { GLANCE } from "../lib/glance.js";
import { fmtTime, fmtDur, dayKeyLabel } from "../lib/time.js";
import { fmtKm, fmtMoney } from "../lib/units.js";

// Tiles for cards whose fold summary doesn't split into a fact and a line (DESIGN.md → Tiles). Imported by cards.js.

const split = (t) => { const m = String(t).match(/^([\d:]+)\s*(AM|PM)?$/i); return m ? [m[1], m[2] || ""] : [t, ""]; };
const until = (iso) => {
  const min = Math.round((new Date(iso) - Date.now()) / 60000);
  return min < 60 ? `in ${Math.max(1, min)} min` : `in ${Math.floor(min / 60)} h ${min % 60} m`;
};

GLANCE.calendar = ({ payload, view, upcoming, events, label }) => {
  if (!payload) return null;
  if (!events?.length) return { big: null, unit: `Nothing ${label}`, line: "" };
  const timed = (upcoming || []).filter((e) => !e.all_day);
  const next = timed[0] || upcoming?.[0];
  if (!next) return { big: String(events.length), unit: `done ${label}`, line: "nothing left" };
  const running = !next.all_day && new Date(next.start) <= new Date();
  const [clock, ampm] = next.all_day ? [null, ""] : split(fmtTime(running ? next.end : next.start));
  const then = timed[1] || (upcoming || []).find((e) => e !== next);
  return {
    big: clock, unit: next.all_day ? `All day · ${next.summary}` : `${running ? `${ampm} till · ` : `${ampm} · `}${next.summary}`,
    line: next.all_day ? "" : running ? "happening now" : view === "today" ? until(next.start) : label,
    sub: then ? `then ${then.summary}${then.all_day ? "" : ` at ${fmtTime(then.start)}`}` : "",
  };
};

GLANCE.finance = ({ balances, spendToday, spendWeek, currency, connected }) => {
  if (!connected || !balances?.length) return null;
  const cash = balances.filter((a) => a.type === "depository" && a.current != null).reduce((n, a) => n + a.current, 0);
  return { big: fmtMoney(cash, currency), unit: "in checking",
           line: `${fmtMoney(spendToday || 0, currency)} spent today${spendWeek != null ? ` · ${fmtMoney(spendWeek, currency)} this week` : ""}` };
};

GLANCE.location = ({ sum, hit }) => {
  if (!sum?.day) return null;
  const day = dayKeyLabel(sum.day, sum.is_today);
  const flown = sum.flight_km > 0 ? ` · ${fmtKm(sum.flight_km)} flown` : "";
  if (sum.home_since) {
    return { big: fmtDur(sum.home_for_min), unit: "at home", line: `${day}: ${fmtKm(sum.km_traveled || 0)}${flown}, ${sum.places || 0} places` };
  }
  return { big: fmtKm(sum.km_traveled || 0), unit: `traveled · ${day}`, line: hit && !flown ? "more than usual" : flown.slice(3) || `${sum.places || 0} places` };
};

GLANCE.music = ({ sum }) => {
  if (!sum?.connected) return null;
  const t = sum.today || {};
  if (!t.plays) return { big: null, unit: "Nothing played today", line: "" };
  return { big: fmtDur(t.listen_min || 0), unit: "listened today",
           line: t.top_track ? `${t.top_track.track} · ${t.top_track.artist}` : `${t.plays} plays` };
};
