# Lists (card `lists`), Watchlist (card `watchlist`), Handled for you (card `activity`)

## Sub-features
- Lists: a chip per list, + list, rename, delete (asks first, with the item count), add items (`Category: item` files a category), tick, remove, and a "trash" chip listing deleted lists and items with Restore.
- Trash: `⌘K Trash` opens the sheet (`.fv-body[data-sheet="trash"]`) with every trashed row: lists, items, debts, beers, watchlist.
- Watchlist: all / movies / shows filter, add as "Title (YYYY) — Service", mark watched, remove.
- Handled for you (was "While you were away"): what the backend filed on its own. "Kept for you" first: unseen kept texts as rows with their file-as choices (Watch / Note / Task, More for the rest); a burst of one kind (four reels in a row) is one row whose choice files them all. Then "Done for you" with Undo, then "Kept earlier" folded. "Looks fine" marks all seen.

## How to get to it (user POV)
- No full views. `⌘K Lists`, `⌘K Watchlist` and `⌘K Handled for you` jump to the tiles `.tile[data-card="lists"]`, `.tile[data-card="watchlist"]`, `.tile[data-card="activity"]`; a tile opens its card as the sheet `card:lists` etc.
- Unseen activity also shows as the tile's ask ("Review" / "Looks fine" in `.tile-acts`) and on Today as `.cx-ask[data-ask-card="activity"]`.
- The New Features list is the Kestrel list here (app.db `lists` / `list_items`), not IDEAS.md.

## Driving it with Playwright
- Lists: `.list-chips .chip` (`.active`), `.chip-n`, `.chip.list-new`, `.widget-note`, `li.check-row`, `.check-name`, `.check-tag`, `button.habit-toggle` (tick), `button.check-drop` (remove), `.widget-add input`.
- Lists delete and trash: `button.list-delete` → `.list-confirm` (`.list-confirm-yes` deletes at once, no toast); `.chip.list-trash` → `ul.trash-list`, `li.trash-row`, `button.trash-restore`; `.widget-note` reports the restore. `GET /api/trash`, `POST /api/trash/{id}/restore`.
- Proof for the trash: make a scratch list by curl, delete it through `.list-confirm`, restore it from `.chip.list-trash`, and see its chip come back with its count. Then delete it and `DELETE FROM trash` its rows.
- Watchlist: `.widget-actions .chip` (all / movies / shows), `button.habit-toggle` (title "Mark watched").
- Handled for you: `.widget.handled`, `.hfy-head` ("Looks fine"), `.hfy-group` (`.you` on Kept for you; `.hfy-fold` toggles Kept earlier), `ul.hfy-list`, `li.hfy-row` (`.done`, `.undone`), `.hfy-title`, `.hfy-why`, `.hfy-acts .pbtn` (file as), `.act-err`.
- `GET /api/lists`, `GET /api/watchlist`, `GET /api/activity`.
- Proof: clicking a `.list-chips .chip` swaps the `li.check-row` items.

## Gotchas
- Remove (a list row, a watchlist row) is held for the undo toast (`src/lib/undo.js` holdDelete): the row leaves the screen at once and the DELETE is sent only when the toast expires, about 8s later. Undo sends nothing. Deleting a whole list is sent at once after the confirm and cascades to its items. Every delete lands in the trash table, so clean that up after a rig run too. Ticking and mark-watched write at once with no undo. In a rig, `page.route` the non-GET `/api` calls, or the expiry deletes real data.
- **Handled for you's file-as buttons call the model** and write at once (a burst row sends one per item); Undo reverts a real write already applied. Fake non-GET `/api` before clicking either.
