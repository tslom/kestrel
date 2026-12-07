# Phone door (Settings → Phone, and the phone's own page on :8791)

## Sub-features
- Settings → Phone: your Tailscale login, the On/Off switch (off = the door's port isn't open), four steps that tick as they become true (Tailscale up, Serve pointed at the door, a phone paired, notifications on), Pair a phone (QR + an 8-digit code, 10 minutes, once), the paired devices with Remove, a test notification, the last few events.
- The phone's page (served by the door, not by the desk): pair by code or by the QR's link, the cards that are waiting with Allow / Deny, "Turn on notifications", "Unpair this phone", and the unreachable state (last cards shown with buttons off, "Mac unreachable since …").
- The phone's page also answers plans (Start / Keep planning, with a note only with Messages on) and questions (option buttons; "Or type your own answer" only with Messages on), and with Messages on lists the open tabs with "What it said last" and a Send box.
- Settings → Phone → "Messages from <device>": the per-device `reply` switch, Off on a new pairing. With a passkey set up it also shows "Remove Face ID".
- Face ID (the phone's page, under the cards): "Set up Face ID" makes a platform passkey; then any typed text (Send to a tab, a typed answer, a Keep planning note) asks for Face ID first, and one Face ID covers five minutes. Without a passkey a tab shows "Set up Face ID below to message this tab." 
- A shell card on the phone shows the command laid out one step per line (the same tokens as the desk), its paths and hosts, Claude's words under it, and the independent explanation box once Haiku answers (`permission_explained`; the door reads the per-card cache).
- A card answered on the phone settles at the desk too (`permission_answered` or `question_answered` on the tab's socket). Every winning answer is echoed with `by` ("desk" or "phone"); a desk click that lost the race is replaced and reads "from the phone, which answered before you".
- Time limits (F4): a token rotates silently (`X-Kestrel-Token` response header) once it is a day old and dies 14 days after issue (the phone pairs again); a card older than 30 minutes shows "answer it at the desk" on the phone (410); an answer or reply from a page whose last status is over 2 minutes old is a 412. Settings → Phone says when an unused phone lapses.
- The push: a card that has waited 20s with nobody at the desk sends one notification per card, naming the tab only.

## How to get to it (user POV)
- `⌘K Settings`, then the Phone section.
- The phone: `https://<machine>.<tailnet>.ts.net:8443`, which Tailscale Serve proxies to `127.0.0.1:8791`. Nothing else reaches the door in real use.

## Driving it with Playwright
- Settings: `.phone-access`, `input.phone-login`, the switch is `.set-seg` with aria-label "Phone access", `.phone-steps li` (`.done`), `.phone-pair`, `img.phone-qr`, `.phone-code`, `.phone-device`. `GET/PUT /api/phone`, `POST /api/phone/pair`, `DELETE /api/phone/devices/{id}`, `POST /api/phone/test-push`.
- The door's page is plain HTML in `backend/app/phone_page/` (not in frontend/src, so its ids aren't checked here): #pair, #pair-code, #card-list, .card (.card-permission, .card-plan, .card-question), .card-btns, .q-opt (.on), textarea.draft, #tab-list, .tab, .tab-send, #unreachable, #notify, #state.
- Cheapest render rig for the page: a script that imports `app.phone` with `DASHBOARD_DATA_DIR` set to a scratch dir, puts stand-in Links (with `key`, `closed`, `last_text`, `turn`, `inbox`, `open_request`, `send_json`) into `console_link.links`, redeems a code for a token, `set_reply`s it, and serves `phone.door` with uvicorn on a spare port; preset the token in localStorage and send `Tailscale-User-Login` via `extraHTTPHeaders`. Check it in WebKit at 390×844.
- Settings: the Messages switch is `.set-seg` with aria-label "Messages from <device>" (`PUT /api/phone/devices/{id}` `{"reply": bool}`).
- Use a scratch backend and scratch data, with the door on a spare port: `DASHBOARD_DATA_DIR=/tmp/x BACKEND_PORT=8799 PHONE_DOOR_PORT=8795 … uvicorn app.main:app --port 8799 --lifespan off`, then `PUT /api/phone {"owner_login": "owner@example.com", "enabled": true}`.
- Every request to the door needs `Tailscale-User-Login`. Playwright's `extraHTTPHeaders` covers page requests but **not** the service worker's own fetches, so for anything touching the worker (offline shell, push) put the stand-in for Serve in front: `python backend/scripts/phone_serve_sim.py http://127.0.0.1:8795 owner@example.com 8796` and browse `http://127.0.0.1:8796`.
- A real card: open `ws://127.0.0.1:8799/ws/console`, send `{"type":"start","model":"haiku","permission_mode":"default","profile":"general","tab":"t1","attach":false}` then a `user` message that needs a write tool (task_create), and wait for `permission_request`. Proof is the three together: the card in `GET /api/status` on the door, `permission_answered` + `tool_result` on the socket after Allow, and the row in the scratch app.db.
- A push arriving: Chrome over CDP, `ServiceWorker.deliverPushMessage`, then `registration.getNotifications()`.
- Face ID locally: WebKit has no virtual authenticator. Use Chrome over CDP (`WebAuthn.enable`, `WebAuthn.addVirtualAuthenticator` with transport internal and isUserVerified true) against a rig door whose `phone_passkey.origin_and_rp` is patched to `http://localhost:<port>` and RP `localhost`. The real check is on the iPhone, at the ts.net origin.
- pytest holds the rest: `tests/test_phone_passkey.py` (a software authenticator: replay, wrong key, origin, counter, window), `tests/test_phone.py` (allowlist, guard, pairing, stale ids, push timing), `tests/test_webpush.py` (RFC 8291's example).

## Gotchas
- Never point the rig's door at the real app.db with the switch on: `enabled` is a row in app.db, and the real backend would open the real door on its next start.
- The real-card journey runs a real Haiku turn and leaves a session in the vault's session list.
- Headless browsers can't subscribe to push ("permission denied"), and no local rig reaches Apple's push service. Real delivery is only provable on the phone: Settings → Phone → Test notification.
- Switching off in Settings closes the port; a page already open on the phone then reads "Unreachable", which is also how a sleeping Mac looks.
- `tailscale serve` is the user's command to run. Don't run it, or `serve reset`, from a session.
