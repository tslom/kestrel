"""Settings → "Open Kestrel's browser": its own Chrome profile, opened by hand to sign in once."""

import asyncio

import pytest

from app import browser_flows as bf


class Page:
    def __init__(self):
        self.url, self.closed, self.front = "about:blank", False, 0

    def is_closed(self):
        return self.closed

    async def goto(self, url):
        self.url = url

    async def bring_to_front(self):
        self.front += 1


class FakeBrowser(bf.Browser):
    """The real Browser's bookkeeping, with a fake page instead of Playwright."""

    async def page(self):
        if self._page is None:
            self._ctx, self._page = object(), Page()
        return self._page

    async def close(self):
        self.by_hand = False
        self._ctx = self._page = None


@pytest.mark.parametrize("given,want", [
    ("", ""), (None, ""), ("about:blank", "about:blank"),
    ("https://www.gradescope.com", "https://www.gradescope.com"),
    ("brightspace.usc.edu", "https://brightspace.usc.edu"),
])
def test_addresses_it_will_open(given, want):
    assert bf.openable(given) == want


@pytest.mark.parametrize("bad", ["file:///etc/passwd", "javascript:alert(1)", "not a url"])
def test_anything_but_a_web_page_is_refused(bad):
    with pytest.raises(bf.HTTPException):
        bf.openable(bad)


def test_opened_by_hand_it_shows_open_goes_where_asked_and_comes_forward():
    b = FakeBrowser()
    assert bf._state(b)["open"] is False
    state = asyncio.run(bf.open_by_hand(b, "https://www.gradescope.com"))
    assert state["open"] is True and state["url"] == "https://www.gradescope.com"
    assert b.by_hand and b._page.front == 1
    assert state["profile"].endswith("browser-profile")
    asyncio.run(bf.open_by_hand(b, ""))
    assert b._page.url == "https://www.gradescope.com", "no address: it stays where it is"


def test_a_window_opened_by_hand_isnt_idle_closed_mid_sign_in(monkeypatch):
    b = FakeBrowser()
    asyncio.run(bf.open_by_hand(b, ""))
    b._used = 0.0
    calls = []

    async def fake_sleep(s):
        calls.append(s)
        if len(calls) > 2:
            b._ctx = None            # the user closed the window

    monkeypatch.setattr(bf.asyncio, "sleep", fake_sleep)
    asyncio.run(b._close_when_idle())
    assert b._page is not None, "still open after many idle checks"


def test_closing_it_forgets_the_by_hand_flag():
    b = FakeBrowser()
    asyncio.run(bf.open_by_hand(b, ""))
    asyncio.run(b.close())
    assert not b.by_hand and bf._state(b)["open"] is False


def test_the_routes_are_mounted(router_client):
    client = router_client(bf.router)
    assert client.get("/api/browser").json()["open"] in (True, False)
    assert client.post("/api/browser/open", json={"url": "javascript:x"}).status_code == 400
