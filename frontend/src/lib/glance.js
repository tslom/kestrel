import { NEEDS } from "./salience";

// A tile's collapsed state (plan/Tile.jsx): one big fact, one line, a state. Design: DESIGN.md → Tiles.
// A widget that knows better registers its own in GLANCE; everything else reads its hook's summary.

const FIGURE = /^((?:\$|−|-)?\d[\d,.:]*(?:\s?(?:h|m|min|km|mi|%|kcal|g))?(?:\s\d+m)?)\s+(.+)$/;

/** { big, unit, line } from a fold summary like "39 to review · 38 unread". */
export function fromSummary(summary) {
  const parts = String(summary || "").split(" · ").map((s) => s.trim()).filter(Boolean);
  if (!parts.length) return { big: null, unit: "", line: "" };
  const m = parts[0].match(FIGURE);
  const rest = parts.slice(1).join(" · ");
  return m ? { big: m[1], unit: m[2], line: rest } : { big: null, unit: parts[0], line: rest };
}

// Per-widget glances, keyed by desk id: (card) => { big, unit, line, sub } or null for the generic one.
export const GLANCE = {};

/** The state a tile's dot and glow say: "err", "you", "run" or "". */
export function toneOf(card) {
  if (card?.error) return "err";
  if (card?.level === NEEDS) return "you";
  if (card?.refreshing) return "run";
  return "";
}

export function glanceOf(id, card) {
  const own = GLANCE[id]?.(card);
  if (own) return own;
  if (card?.level == null && !card?.error) return { big: null, unit: "…", line: "" };
  return fromSummary(card.summary);
}
