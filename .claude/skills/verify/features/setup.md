# Setup (sheet `setup`, Settings → Setup)

## Sub-features
- One row per macOS permission Kestrel uses: Microphone, Notifications, Accessibility, Screen Recording, Automation for Messages, Contacts and Reminders, Full Disk Access. Each has a dot, its state (On / Off / Not asked yet / Can't tell), a one-line reason, a detail line when it isn't on, and one button: "Allow" while macOS can still ask, "Open Settings" otherwise.
- First launch: the sheet opens by itself once when anything is off or unasked.
- Settings → Setup also holds "Kestrel's browser": Open / Bring forward and Close for Kestrel's own Chrome (the profile replays use), an optional address, whether it's open and on what page, and a note that it's separate from everyday Chrome.
- The same list is a section of Settings. It re-reads every 3s while visible.
- A note at the top when the server wasn't started by Kestrel.app (the grants shown are then the terminal's).

## How to get to it (user POV)
- `⌘K Setup`, or `⌘K Settings` and scroll to Setup.
- A fresh profile (no `kestrel.setup.seen` in localStorage) gets the sheet on load.

## Driving it with Playwright
- `.fv-body[data-sheet="setup"]`, `.setup-sheet`, `.setup-lede`, `.setup-item` (one per row, `data-setup` = the id, class = the state), `.setup-dot`, `.setup-state`, `.setup-detail`, the row's `.pbtn`.
- `GET /api/setup` → `{sections: [{id, title, items: [{id, title, reason, state, detail, action}]}], missing, in_app}`; `POST /api/setup/{id}/fix`.
- Kestrel's browser: `.kestrel-browser`, its address input (aria-label "Address to open in Kestrel's browser"); `GET /api/browser` → `{open, url, profile}`, `POST /api/browser/open` `{url}`, `POST /api/browser/close`.
- Proof: the rows match `curl /api/setup`; clicking a row's button hits your `page.route` stub for `/api/setup/{id}/fix` (or calls `getUserMedia` for the mic).

## Gotchas
- `POST /api/setup/{id}/fix` is real: it opens System Settings, launches Messages / Contacts / Reminders hidden and shows macOS prompts. Route it in a rig.
- `POST /api/browser/open` opens a real, visible Chrome window on the user's screen. Route all three browser calls in a rig.
- Run from a terminal backend, every state is the terminal's grant, not Kestrel's. Only Kestrel.app answers Notifications.
- The auto-open happens once per browser profile; clear `kestrel.setup.seen` to see it again.
