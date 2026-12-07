# Food (card `food`, sheet `food`)

## Sub-features
- Tile: kcal / protein glance; clicking it opens the sheet (no card body any more). The today tab holds quick-add search (also takes an 8–14 digit barcode), usuals chips, weigh-in, portion questions, close the day, and the dining-dollars line.
- Sheet tabs: today (± servings, delete, suggestions), menus (today / tomorrow, hall and meal chips, + to log), week (bars, coverage, weights), setup (profile form).

## How to get to it (user POV)
- `⌘K Food`, or clicking the tile `.tile[data-card="food"]`, opens the sheet.

## Driving it with Playwright
- Sheet today tab: `ul.food-bars`, `li.food-bar`, `.food-bar-value`, `.food-bar-fill`, `.food-add input`, `ul.food-hits` (results select on **mousedown**), `.food-usuals .chip`, `.food-weigh input`, `ul.food-asks .chip`, `.food-dd`.
- Sheet: `.chip-row .chip` (today / menus / week / setup), `ul.food-entries`, `.food-step button`, `button.food-x`, `ul.food-menu-items`, `ul.food-plates .chip`, `ul.food-week-bars`, `label.food-field`, `.food-note`.
- `GET /api/food/day`, `/api/food/search?q=`, `/api/food/menus?day=`, `/api/food/week`.
- Proof (read-only): typing in `.food-add input` lists `ul.food-hits li`; the week tab draws `ul.food-week-bars`.

## Gotchas
- **Opening the menus tab can spend model usage**: `GET /api/food/menus` estimates any unestimated menu item via `agent.ask`, and the tab re-polls every 20s. Don't leave it open.
- Log / restore / repeat / plates get an undo toast; servings ±, close-day (also writes a habit check-in), weigh-in, portion answers and setup save don't.
- The sheet jumps to setup by itself when setup is needed and nothing is logged.
- Barcode lookup hits Open Food Facts.
