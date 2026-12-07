# Calendar (card `calendar`, sheet `calendar`) and Office hours (card `courses`)

## Sub-features
- Tile: the next event as its glance and a leave-by ask; clicking it opens the sheet (no card body any more).
- Sheet: range picker, "Next up" countdowns, "Load" bars of booked hours, "Agenda" by day with "Xh free" gaps and all-day banners.
- Office hours card: today or all classes, approve / dismiss on proposed changes.

## How to get to it (user POV)
- `⌘K Calendar`, or clicking the tile `.tile[data-card="calendar"]` in the Plans room, opens the sheet (defaults to this week).
- `⌘K Office hours` only jumps to the tile (`.tile[data-card="courses"]`); it has no full view.

## Driving it with Playwright
- Tile data: `/api/calendar?range=today` and `/api/leave`.
- Sheet: `.cal-next`, `.cal-next-when`, `section.slice-day`, `.cal-booked`, `.cal-banners`, `.cal-gap`, `.cal-gap-label`. The range is the `.range-menu` select ("this week" etc.).
- Office hours: `.chip` "all classes" / "today", `.oh-proposal` with `.chip` "approve" / "dismiss", `.course-open`. `/api/courses`.
- School, on the Office hours card: `.school-moves` (next 3 moves from `/api/school/next`), `.school-gpa` with the `.school-assume` input (re-fetches `/api/school/projection?assume=N`; kept in localStorage `school_assume`). Proof: changing `.school-assume` changes the projected GPA. A fresh browser opens the first-run setup sheet over the desk: set localStorage `kestrel.setup.seen` first.
- Proof: `.slice-day` sections render, or the text "Nothing scheduled in this range.".

## Gotchas
- Data is live (school Google account). The OAuth refresh token expires ~7 days (External/Testing consent): a `.widget-error` may be that, not your change.
- Only today−7 … today+35 is kept synced; a colder range syncs from Google on first read (slow, and it writes the cache).
- Calendar has no metrics; use health or weather to exercise metric chips.
- "approve" on an office-hours proposal writes into the course note in the vault. Don't click it to verify.
- The `day:YYYY-MM-DD` sheet is Health's, not Calendar's (see health.md).
