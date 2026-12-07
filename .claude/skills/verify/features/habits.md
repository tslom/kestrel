# Habits (card `habits`, sheet `habits`)

## Sub-features
- Tile: how many are done today of how many, the longest streak (or what's left), "N left tonight" after 8pm.
- Sheet: a row per habit over a Week or 4 weeks span; done days join into one capsule, a missed day is a quiet dot, today's cell is a ring to tap. Any cell toggles (with an undo toast). Rename (click the name), archive, delete (on row hover), add.

## How to get to it (user POV)
- The tile `.tile[data-card="habits"]` in the Plans room grows into the sheet; `⌘K Habits` opens the same sheet.

## Driving it with Playwright
- Sheet: `.habits`, `.hb-sum`, `.habits .seg button` (Week / 4 weeks, role=tab), `.hb-grid` (`.wide` at 4 weeks), `.hb-row`, `.hb-day` (`.today`), `button.hb-rename`, `button.hb-cell` (`.done` / `.miss` / `.na`, `.s` / `.e` at a run's ends, `.today`), `.hb-streak` (`.hot` at ≥7), `.hb-acts .pin-mini`, `form.habit-add`.
- `GET /api/habits/history?days=7` (or 28), `POST /api/habits/{id}/checkin`, `PATCH /api/habits/{id}`, `DELETE /api/habits/{id}`.
- Proof: with writes faked, a click on `.hb-cell.today` sends one checkin POST for today and the undo toast reads "Checked off …".

## Gotchas
- Check-ins are real data and toggle at once (the toast offers undo). In a rig, stub non-GET `/api` with `page.route` and check the request it sent.
- Archive and Delete use `window.confirm`; a dialog blocks Playwright until handled, and Delete erases history.
- Day keys are `db.day_key()` (4am rollover): near midnight "today" is yesterday on purpose.
- Closing the Food day and weighing in tick habits too ("Log food", "Weigh in").
