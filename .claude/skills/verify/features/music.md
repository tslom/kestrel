# Music (card `music`, sheet `spotify`)

## Sub-features
- Card: today's lede (Listened, Tracks) and the most-repeated track.
- Card player row (`src/widgets/NowPlaying.jsx`): album art, track over artist, previous / play-pause / next, and a device picker (`select.np-device`, a change moves playback there). With a read-only Spotify sign-in it shows "Reconnect Spotify" instead (`.np-ask`). A refusal (no device, Premium) shows under it in `.np-note`.
- Settings → Music: "Start music when a Lock In event begins" (`[aria-label="Lock In music"]`, off by default) and the focus playlist (`[aria-label="Focus playlist"]`).
- Sheet bands: Listening (Plays, Artists, New artists, Longest sitting + daily minute bars), When (24-hour bars), Artists, Tracks, On repeat, Plays (browser by day), Genres (Last.fm).

## How to get to it (user POV)
- `⌘K Music` opens sheet key `spotify` (tab "Music"). The card is the tile `.tile[data-card="music"]`.

## Driving it with Playwright
- Card: `.music-line`, `.music-track`, `.music-artist`, `.music-count`.
- Sheet: `.hero-row`, `.hero-value`, `.hero-label`, `svg.chart-svg` (aria-label "bar chart, N bars, max …"), `.bar-seg.seg-music`, `.slice-day`, `.day-note`, `.range-tab`.
- `/api/spotify/summary` (card), `/api/spotify?range=…&metric=plays|listen_min|novelty|top_repeat|shape` (default this week), `/api/lastfm?metric=genres|coverage`.
- Proof: the Listening band's Plays `.hero-value` is a number; Artists and Tracks bands render.
- Player: `.np`, `.np-track`, `.np-artist`, `.np-play`, `.np-device`, `.np-note`, `.np-ask`. `GET /api/spotify/player` (`{state, devices}` or `{error: {kind, message}}`), `POST /api/spotify/player` `{action, query, kind, device}`, `GET/PUT /api/spotify/lockin`. The card is the tile in the Places room; click it to grow it.

## Gotchas
- Live Spotify. Not connected → the card says to run `python -m app.providers.spotify authorize`.
- Every player button is a real write to the user's Spotify (it plays out loud). The rig refuses the POST (409), so `page.route` both `/api/spotify/player` calls and assert on what the stub caught.
- Genres renders nothing until Last.fm answers; its failure shows only inside that band.
- "first heard this week" under New artists ignores the picked range (known label quirk).
- Re-importing the Extended history export is idempotent (memory: spotify export re-import).
