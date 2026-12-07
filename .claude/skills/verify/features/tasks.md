# Tasks (card `tasks`, sheet `tasks`)

## Sub-features
- Tile: overdue / due-today glance and its asks; clicking it opens the sheet (no card body any more).
- Sheet ("All tasks"): quick-add at the top (parses `@ 5pm` and shows a due hint), open / waiting / someday, sort-by-category and show-deferred toggles, click a title for details, done / drop / pin per row.

## How to get to it (user POV)
- `⌘K Tasks`, or clicking the tile `.tile[data-card="tasks"]`, opens the sheet (its tab reads "All tasks").

## Driving it with Playwright
- Sheet: `.task-quick input` (aria-label "New task"), `.task-add-hint`, `.chip-row .chip` (toggles), `h3.widget-sub` (sections), `button.task-title-btn` (aria-expanded) → `.task-detail`, `.task-detail-fields`, `.task-meta`.
- `GET /api/tasks/today` (card), `GET /api/tasks?status=open|waiting|someday` (sheet), `POST /api/tasks`, `POST /api/tasks/{id}/status`.
- Proof (read-only): typing `foo @ 5pm` in `.task-quick input` shows `.task-add-hint` without pressing Enter.

## Gotchas
- Tasks are real data in app.db. Done and Drop in the sheet, and adding a task, have no undo.
- To exercise a write, add a task titled e.g. "verify-skill scratch", then delete it with `sqlite3 -cmd '.timeout 5000' backend/data/app.db` (see CLAUDE.md), and say so in the report.
- `tasks.md` in the vault is generated from app.db; never check it as the source.
