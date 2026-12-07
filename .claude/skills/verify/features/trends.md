# Trends (card `trends`, sheet `trends`)

## Sub-features
- Tile: the energy score, the day it's for, and whether it's usual against your own days ("a usual day for you" or the delta); "Waiting on Health" while the Google sign-in has lapsed.
- Sheet: one Series / Patterns / Sleep control in the head; a lapsed Google sign-in is one banner with "Reconnect Google (personal)" (`ui/Reconnect.jsx`), and each health row then reads "waiting on the Health sign-in" instead of the provider's error.
- Sheet modes: **series** (range menu, metric chips, "+ N more" / "fewer", one sparkline per picked metric; defaults sleep hours, steps, energy), **patterns** (correlation pairs, window 90d / 1y / all, listening-only, include same-source), **sleep** (stage chart for this week / last week / this month).
- This is where the metric chips are: use it to exercise `metric=`.

## How to get to it (user POV)
- The tile `.tile[data-card="trends"]` in the Health room grows into the sheet; `⌘K Trends` opens the same.

## Driving it with Playwright
- Modes: `.trends .sheet-head .seg button` (Series / Patterns / Sleep, role=tab, aria-selected); range `select[aria-label="Range"]`.
- Lapsed login: `.lapsed-login`, `.reconnect`, `.trend-wait`; `GET /api/status/connection/health`.
- Metric chips: `.chip-row.metrics .chip` (text drops `health:` and turns `_` into spaces, e.g. "sleep hours"), `.chip-more`.
- Rows: `.trend-row`, `.trend-label`, `svg.spark` (aria-label "sparkline, min …"), `.spark-empty`.
- Patterns: `.patterns`, `.patterns-intro`, `.corr-row`, `.corr-feat`, `.corr-dir`, `.corr-r`, `.corr-tent`.
- Sleep: `.sleep-stages`, `rect.sleep-seg`, `.sleep-legend`.
- `/api/trends/metrics`, `/api/trends?range=&metric=`, `/api/trends/correlations?window=…`.
- Proof: three `.trend-row` by default; toggling a metric chip changes the count.

## Gotchas
- Own state, not `useSheetData`; the head's pin and refresh appear only in series mode.
- `health:*` metrics can trigger the live Fitbit backfill (health.md).
- Empty: "Pick a metric above.", "No significant patterns in this window yet…".
