import { flushSync } from "react-dom";
import { withTimeout } from "./timers.js";

// A tile and its sheet are one shape (View Transitions; DESIGN.md → Tiles). No API or reduced motion: just change.
const still = () => !document.startViewTransition
  || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

// A WebView starved of frames (hidden window, headless) never finishes one: skip it rather than leave it half-faded.
const MORPH_BOUND_MS = 900;

function run(update, named) {
  const t = document.startViewTransition(() => { flushSync(update); named(true); });
  withTimeout(t.finished, MORPH_BOUND_MS).catch(() => t.skipTransition()).finally(() => named(false));
}

/** Open: `el` (the tile) becomes the sheet `update` renders. */
export function grow(el, update) {
  if (!el || still()) { update(); return; }
  el.style.viewTransitionName = "sheet";
  run(update, () => { el.style.viewTransitionName = ""; });
}

/** Close the last sheet back into the tile that opened it, if that tile is on screen. */
export function shrink(key, update) {
  const tile = document.querySelector(`[data-tile-sheet="${CSS.escape(key)}"]`);
  if (!tile || still()) { update(); return; }
  run(update, (after) => { tile.style.viewTransitionName = after ? "sheet" : ""; });
}
