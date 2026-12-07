# The rooms desk (the only desk)

## Sub-features
- Sidebar of rooms (Today, Plans, People, Money, Health, Places, Mind, then Map and Notes), badges counting each room's asks. Under 1100px it folds to an icon rail.
- A page per room: its cards as tiles (`src/plan/Tile.jsx`): one big fact and a line from `src/lib/glance.js`, a state dot and glow (amber needs you, red broken, blue refreshing), and the card's first ask with its buttons and Later on the tile itself. Later snoozes (`GET/POST /api/snoozes`; Undo in the 8s toast wakes it); a tile reads "snoozed" when all its asks are. A click grows the tile into its sheet (`card:<id>`, the card's own widget with a Full view button when it has one); Esc or ✕ shrinks it back.
- Today: the brief line, the console's own asks (approvals, interrupted or limit-stopped tabs, unmerged branches), every other ask grouped by room, then the room doors.
- Floating glass top bar: the day as a sentence (`src/plan/Rooms.jsx` TodaySentence), the glance chips, and the focus line (`src/plan/FocusLine.jsx`): the most urgent ask, its buttons, Later (snooze menu), › to step past it, "n of m". It reads in Today's order (`todayOrder` in Rooms.jsx): approvals, then cut-off tabs, then branches, then room by room.
- The Map room's map stops above the dock (`--dock-h`); the undo toast floats above the dock too.
- The console folds to a centred dock: its whole bar (tabs, state, action, Yes/No / Answer / Resume, usage, model, mode, ⋯, new tab, full screen, the open/fold chevron) over the composer, laid out in flow so a growing composer pushes the bar up. What doesn't fit folds into ⋯ by priority (`src/lib/barHost.js`). A tab a quit or the usage limit cut off shows "cut off" / "usage limit" with Resume on the bar. ⌘J or the chevron opens it as a right-hand column; under 860px the open console takes the page, and a sidebar room click folds it again. The Map room draws the map full-page.
- Sources, a left-behind branch's review and a card with no room open as a sheet over the page; a click on the scrim or Esc closes it.
- Agent visualizer (`src/plan/AgentLayer.jsx`): orbs (default) or off, from Settings → Appearance or the Look lab.

## How to get to it (user POV)
- Open the app. Click a room in the sidebar, or a door on Today. The status chip on the top bar opens Sources.
- A map node, ⌘K card jump or an ask's "Open" lands on the card's room with the card ringed.
- Esc from a room goes back to Today.

## Driving it with Playwright
- Sidebar: `.cx-nav`, `.cx-nav-item[data-room="plans"]` (any room id, `today`, `map`; `vault` opens Notes), `.cx-badge`.
- Pages: `.cx-room` (`.hy-today` on Today), `.cx-room-head`, `.tiles`, `.tile[data-card="tasks"]` (`.you` / `.err` / `.run`, `.focus` when jumped to; `[data-tile-sheet]` names the sheet it opens), `.tile-open` (the whole-tile button), `.tile-fact`, `.tile-line`, `.tile-sub`, `.tile-acts .pbtn`, `.tile-more`, `.tile-snoozed`.
- Asks: on a room page, the tile's `.tile-acts` (Later swaps the buttons for the snooze choices, role=group); on Today, `.cx-asks`, `.cx-ask` (`[data-ask-card]`), `.cx-ask-acts .pbtn`, `.cx-later`, `.hy-group`, doors `.cx-door[data-room-door="money"]`.
- Dock: `.plan-stage.peek > .stage-sheet` over `.prompt-bar`; `.st-fold` (aria-label "Open the conversation" / "Fold the conversation"); `--dock-h` on `.plan` is the dock's height, and a room's page pads its foot by it.
- Top bar: `.plan-top`, `.hy-sentence`, `.hy-focus` (`.blocking` / `.fix`), `.hy-focus-acts .pbtn`, `.hy-later` (role=menu), `[aria-label="Next ask"]`, `.hy-focus-count`.
- Sheet: `.plan.side-wide .plan-side`, `.hy-scrim`, `.side-card` (`.side-x` closes, `.pbtn` "⤢ Full view" when the card has a sheet), `.status-chip` opens Sources.
- Agents: `.agent-layer`, `.cx-agent` (`[data-node]`, `.orbs`, `.flip` near the right edge), `.ag-tag`.
- Proof a room rendered: every `.tile` in `.tiles` is visible in a screenshot with a fact in it; proof a tile opens: after a click on its `.tile-open`, the `.fv-body` whose data-sheet is card: plus the card id holds the widget.

## Gotchas
- Playwright's WebKit Tabs only to text fields (Safari's default); press `Alt+Tab` to walk every control. The .app turns on `tabFocusesLinks` (`backend/desktop_shell.py`), so plain Tab reaches buttons there.
- WebKit doesn't focus a button on click, so a menu opened by a click takes focus itself (the Later menus do) or its keys go to the page.
- Rooms are a CSS grid now, not columns: the old WebKit rule (nothing positioned inside a card) no longer applies to tiles, but still check room pages in WebKit screenshots. The morph is a View Transition, which WebKit and Chrome both have; a screenshot taken inside its 460ms catches a frame of it.
- Later and the focus line's buttons write app.db (snoozes) or act for real; route non-GET `/api` before clicking.
- The top bar's height is measured into `--top-h` on `.plan`; a page or console that starts under it uses `--under-top`.
- The focus line's Yes/No sit under the approval modal's scrim for the tab on screen (the modal answers it); they answer approvals from other tabs directly.
- Habit nudge and undo toast are in `features/map.md`, the ⌘K palette in `features/console.md`.
