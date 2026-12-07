# Plan shell, map and full views

## Sub-features
- Map: one node per card (level, badges, sync ring). Click opens the card in its room (or the sheet, for a card with no room), double-click its full view. Kestrel hub focuses the console; agent dots switch tabs; key legend.
- Full view: a sheet over the room (it grows out of the tile that opened it), a row of open views with a × each and ✕ to close all.
- View pane (Claude's view): seen / preview / terminal / files / plan / tasks.
- Timeline, orphan worktrees (merge / discard), undo toast (⌘Z, 8s), brief line, habit nudge.

## How to get to it (user POV)
- The desk is the rooms desk (`features/desk.md`): the map is the Map room (`.cx-nav-item[data-room="map"]`). Map nodes take Enter / Space.
- Status-bar "view" and "timeline" buttons.
- Esc unwinds: full console → newest full view → the sheet → the room.

## Driving it with Playwright
- Root: `.plan` (`.sheet-up` / `.side-wide` / `.console-full`, plus `[data-cview]` for the room on screen), `.plan-stage` (`.read` / `.peek` / `.full`), `.stage-sheet`, `.prompt-bar`.
- Map: `.map-wrap`, `svg.map`, `g.node` (`.needs` / `.has` / `.quiet` / `.machine`), `g.node[data-card="calendar"]` etc., `.map-hub`, `.agent-dot`, `.key-btn`.
- Full view: `.full-view`, `.sheet-scrim` (a click closes all), `.fv-back`, `.fv-tab` (role=tab, aria-selected), `.fv-x`, `.fv-body[data-sheet="calendar"]` (data-sheet is the sheet key; hidden ones carry `hidden`).
- Sheet chrome: `.expand-head`, `.expand-refreshed`, `button.pin`, `.range-tab` (aria-pressed), `section.band`, `.band-note`; states `.widget-empty`, `.widget-error`, `.skel`.
- Others: `.view-pane`, `.vp-tab`, `.timeline`, `.tl-row`, `.undo-toast`, `.undo-label`, `.undo-x`, `.brief-line`, `.brief-text`, `.habit-nudge`, `.orph`.
- Proof: after ⌘K → Enter, `.fv-body[data-sheet]` for that key is visible and `.fv-tab[aria-selected="true"]` reads its title.

## Gotchas
- Widths are the rooms desk's (`features/desk.md`): the sidebar folds to icons under 1100px, the open console takes the page under 860px.
- Brief line calls the model when the asks change (cached per day + ask set) and renders nothing until it answers.
- Habit nudge pops 1 min after load (at most every 3h, never 23:00–09:00) and can cover clicks; saving it writes check-ins. Dismiss it, don't save.
- Orphan merge / discard and view-pane Save change real git branches and files.
