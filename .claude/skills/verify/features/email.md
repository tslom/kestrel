# Email (card `email`, sheets `email` and `review`)

## Sub-features
- Tile: how many wait to review and who sent the newest, with the queue's ask (Review / Later) on it.
- Sheet, three views in one segmented control: Review (the queue), All mail (a range, local search with a label filter, a "search Gmail too" fallback), Stats (Mail and Senders bands). Each list sits beside an inline reader of the selected message.
- Review: Archive / Unsub / Keep (keys e / u / k), ↵ for the recommendation, ↑/↓ or j to move, a label picker, Undo, Gmail sync. Acting selects the next message.

## How to get to it (user POV)
- The tile `.tile[data-card="email"]` in the People room grows into the sheet; `⌘K Email` opens the same sheet. It opens on Review while anything waits, else All mail.
- `⌘K Email review queue` opens key `review`, the same sheet held on Review. The tile's "Review" opens key `email`.

## Driving it with Playwright
- Sheet: `.mail`, `.sheet-head .seg button` (role=tab, aria-selected; Review / All mail / Stats), `.mail-panes` (holds the keys; focused on open), `.mail-list`, `.mail-row` (`.on` selected, `.unread`), `.mail-row-open`, `.mail-rec`, `.mail-day`, `.mail-found`.
- Search (All mail): `.mail-search input`, `select[aria-label="Only this label"]`, `select[aria-label="Range"]`. `/api/email/labels`, `/api/email/search?q=&label=&gmail=`.
- Reader: `.email-reader.inline` (role=region, aria-label = subject), `.seg` "Formatted" / "Text", `.email-reader-btn`, `.email-body`. `/api/email/{id}/body?html=true`. A citation elsewhere still opens it as a dialog (`.email-reader` role=dialog).
- Review: `.triage`, `.triage-row .pbtn` (`.go` on the recommendation, `kbd` shows its key), `.email-label`, `.email-labels .chip`, `.triage-ai`, `.triage-why`, `.email-done`. `/api/email/queue`, `POST /api/email/{id}/action`, `POST /api/email/{id}/undo`.
- Proof: the tile opens the sheet on Review with the first `.mail-row.on` and its reader; ↓ moves `.on`; with `page.route` faking writes, `e` sends one `POST /api/email/{id}/action` for the selected row and the row leaves.

## Gotchas
- **Archive, Unsub and Keep act on the real Gmail account.** Unsubscribe fires when the undo toast expires and can't be taken back. Fake every non-GET `/api` before pressing e / u / k / ↵ in Review.
- Keys belong to `.mail-panes`: e, u, k and ↵ act while focus is anywhere in the list or the triage bar; inside a text field they type.
- Sync calls Gmail plus Haiku (model usage), ~1 min. "search Gmail too" is a live Gmail call.
