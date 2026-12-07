"""The fast browser path: shortcuts that skip the model, and saved flows replayed without one."""

import asyncio

import pytest

from app import browser_flows as bf, browser_shortcuts as bs, console, console_chrome, console_policy


@pytest.mark.parametrize("text, url", [
    ("open youtube", "https://www.youtube.com/"),
    ("Search YouTube for lofi beats", "https://www.youtube.com/results?search_query=lofi+beats"),
    ("search amazon for usb-c cable please", "https://www.amazon.com/s?k=usb-c+cable"),
    ("google how tall is everest?", "https://www.google.com/search?q=how+tall+is+everest"),
    ("google maps", "https://www.google.com/maps"),
    ("can you open reddit", "https://www.reddit.com/"),
    ("search for ramen on yelp", "https://www.yelp.com/search?find_desc=ramen"),
    ("open spotify and search for taylor swift", "https://open.spotify.com/search/taylor+swift"),
    ("go to GitHub.com/Anthropics", "https://GitHub.com/Anthropics"),
])
def test_a_clear_intent_is_a_url(text, url):
    assert bs.match(text).url == url


@pytest.mark.parametrize("text", [
    "search amazon for headphones and tell me the cheapest",   # a second job
    "search amazon for it",                                    # leans on the conversation
    "open notes.md",                                           # a file, not a site
    "open the file notes.md",
    "find a recipe for me",
    "what is on youtube",
    "open youtube\nand play the first video",
    "open google docs and search for budget",                  # docs has no search URL
])
def test_anything_more_goes_to_the_model(text):
    assert bs.match(text) is None


class _State:
    profile = "general"


@pytest.mark.parametrize("profile, payload, hit", [
    ("general", {"text": "open youtube"}, True),
    ("study", {"text": "open youtube"}, True),
    ("dev", {"text": "open youtube"}, False),
    ("general", {"text": "open youtube", "phone": True}, False),
    ("general", {"text": "open youtube", "context": [{"label": "x"}]}, False),
])
def test_shortcuts_only_where_the_message_is_all_there_is(profile, payload, hit):
    state = _State()
    state.profile = profile
    assert (console.shortcut_for(payload, state) is not None) is hit


STEPS = [
    {"do": "goto", "url": "https://shop.example/s?k={query}", "expect": {"title": "Shop"}},
    {"do": "fill", "target": {"label": "Search"}, "value": "{query}"},
    {"do": "click", "target": {"role": "button", "name": "Go"},
     "expect": {"visible": {"role": "heading", "name": "Results"}}},
    {"do": "click", "target": {"role": "button", "name": "Buy now"}, "confirm": True},
]


def test_steps_are_checked_before_they_are_kept():
    with pytest.raises(bf.FlowError, match="undeclared param"):
        bf.normalize(STEPS, [])
    with pytest.raises(bf.FlowError, match="accessible name"):
        bf.normalize([{"do": "click", "target": {"role": "button"}}], [])
    with pytest.raises(bf.FlowError, match="needs a locator"):
        bf.normalize([{"do": "click", "target": {"css": "#go"}}], [])
    with pytest.raises(bf.FlowError, match="http"):
        bf.normalize([{"do": "goto", "url": "javascript:alert(1)"}], [])
    clean = bf.normalize(STEPS, ["query"])
    assert clean[3]["confirm"].startswith("this step commits")


def test_a_param_is_encoded_for_where_it_lands():
    assert bf.fill("https://x.example/s/{q}?k={q}", {"q": "a b/c"}, url=True) == \
        "https://x.example/s/a%20b%2Fc?k=a+b%2Fc"
    assert bf.fill("{q}", {"q": "a b/c"}) == "a b/c"


def test_a_flow_reads_as_playwright_with_role_and_label_locators():
    code = bf.to_code("shop-buy", ["query"], bf.normalize(STEPS, ["query"]))
    assert "def shop_buy(page, query):" in code
    assert "page.get_by_label('Search', exact=True).fill(query)" in code
    assert "page.get_by_role('button', name='Go', exact=True).click()" in code
    assert "to_be_visible()" in code and "asks first" in code


def test_save_repair_retire_and_the_misses_that_retire_it(dbfile):
    bf.save("shop-buy", "buy a thing", ["query"], STEPS, learned_ms=95_000, learned_calls=14)
    assert bf.urls("shop-buy") == ["https://shop.example/s?k={query}"]
    f = bf.repair("shop-buy", 2, {"do": "click", "target": {"role": "button", "name": "Search"}})
    assert f["steps"][2]["target"]["name"] == "Search" and f["repairs"] == 1
    for _ in range(bf.RETIRE_AFTER):
        bf.record_run("flow", "shop-buy", 900, False, 2, "nothing matches")
    assert bf.listing() == [] and bf.listing(include_retired=True)[0]["retired_at"]
    bf.save("shop-buy", "buy a thing", ["query"], STEPS)
    f = bf.get("shop-buy")
    assert f["retired_at"] is None and f["learned_ms"] == 95_000, "a re-save keeps the learned time"
    bf.record_run("flow", "shop-buy", 1200, True)
    bf.record_run("shortcut", "youtube", 40, True)
    speed = bf.speed()
    assert speed["flows"] == [{"name": "shop-buy", "runs": 1, "median_ms": 1200, "learned_ms": 95_000}]
    assert speed["shortcuts"][0]["name"] == "youtube"


class FakeLoc:
    def __init__(self, page, key, n):
        self.page, self.key, self.n = page, key, n

    @property
    def first(self):
        return self

    def nth(self, i):
        return FakeLoc(self.page, self.key, 1 if i < self.n else 0)

    async def wait_for(self, state, timeout):
        if not self.n:
            raise TimeoutError("timeout")

    async def count(self):
        return self.n

    async def click(self, timeout=None):
        self.page.did.append(("click", self.key))
        self.page.after_click(self.key)

    async def fill(self, value, timeout=None):
        self.page.did.append(("fill", self.key, value))


class FakePage:
    def __init__(self, elements):
        self.elements, self.did, self.url = elements, [], ""

    def get_by_role(self, role, name, exact=True):
        return FakeLoc(self, (role, name), self.elements.get((role, name), 0))

    def get_by_label(self, label, exact=True):
        return FakeLoc(self, ("label", label), self.elements.get(("label", label), 0))

    async def goto(self, url, timeout=None):
        self.url = url
        self.did.append(("goto", url))

    async def title(self):
        return "Shop"

    def after_click(self, key):
        if key == ("button", "Go"):
            self.elements[("heading", "Results")] = 1


def test_replay_runs_to_the_confirm_step_and_stops_there():
    page = FakePage({("label", "Search"): 1, ("button", "Go"): 1, ("button", "Buy now"): 1})
    steps = bf.normalize(STEPS, ["query"])
    stopped = asyncio.run(bf.run_steps(page, steps, {"query": "usb c"}, timeout=50))
    assert stopped == 3
    assert page.did[0] == ("goto", "https://shop.example/s?k=usb+c")
    assert ("fill", ("label", "Search"), "usb c") in page.did
    assert asyncio.run(bf.run_steps(page, steps, {"query": "x"}, start=3, confirmed=True,
                                    timeout=50)) is None
    assert page.did[-1] == ("click", ("button", "Buy now"))


def test_a_missing_or_ambiguous_element_fails_its_step():
    page = FakePage({("label", "Search"): 1, ("button", "Go"): 2})
    with pytest.raises(bf.StepFailed) as e:
        asyncio.run(bf.run_steps(page, bf.normalize(STEPS, ["query"]), {"query": "x"}, timeout=50))
    assert e.value.index == 2 and "2 elements match" in e.value.why
    page = FakePage({("label", "Search"): 1, ("button", "Go"): 1})
    page.after_click = lambda key: None
    with pytest.raises(bf.StepFailed) as e:
        asyncio.run(bf.run_steps(page, bf.normalize(STEPS, ["query"]), {"query": "x"}, timeout=50))
    assert e.value.index == 2 and "heading" in e.value.why, "the expect after a step is checked"


def test_replay_cards_like_a_chrome_action():
    assert not console_policy.replay_card(console_policy.BYPASS, ["https://www.chase.com/"])
    assert console_policy.replay_card("default", ["https://www.youtube.com/"])
    assert not console_policy.replay_card(console_policy.AUTO, ["https://www.youtube.com/"])
    assert console_policy.replay_card(console_policy.AUTO, ["https://www.amazon.com/checkout"])


def test_the_watch_times_this_turns_chrome_work():
    t = [10.0]
    w = console_chrome.ChromeWatch(lambda: t[0])
    assert w.learned() == (None, None)
    w.after(console_chrome.BROWSER_TOOL_PREFIX + "navigate", "ok", failed=False)
    t[0] = 52.5
    w.after(console_chrome.BROWSER_TOOL_PREFIX + "computer", "ok", failed=False)
    assert w.learned() == (42_500, 2)
    w.new_turn()
    assert w.learned() == (None, None)


@pytest.mark.anyio
async def test_a_shortcut_turn_never_reaches_the_model_but_the_next_turn_hears_of_it(dbfile, monkeypatch):
    from tests.test_console_queue import FakeClient, FakeWS, _until
    opened = []
    monkeypatch.setattr(console.failures, "record", lambda *a, **kw: None)
    monkeypatch.setattr(console, "ClaudeSDKClient", FakeClient)
    monkeypatch.setattr(bs, "run", lambda s: opened.append(s.url) or 12)

    async def plain(client, ws):
        async for m in client.receive_messages():
            yield m
    monkeypatch.setattr(console, "_with_suggestions", plain)
    ws = FakeWS()
    task = asyncio.create_task(console.console_ws(ws))
    ws.feed({"type": "start", "permission_mode": "default"})
    await _until(lambda: FakeClient.instance is not None)
    client = FakeClient.instance
    ws.feed({"type": "user", "text": "search youtube for lofi"})
    await _until(lambda: ws.of("result"))
    assert opened == ["https://www.youtube.com/results?search_query=lofi"]
    assert client.prompts == []
    assert ws.of("text_delta")[-1]["text"] == 'Searched YouTube for "lofi" in Chrome.'
    assert ws.of("result")[-1]["duration_ms"] == 12 and not ws.of("result")[-1]["is_error"]
    assert bf.speed()["shortcuts"] == [{"name": "youtube", "runs": 1, "median_ms": 12}]
    ws.feed({"type": "user", "text": "play the second one"})
    await _until(lambda: client.prompts)
    assert "without you" in client.prompts[0] and "play the second one" in client.prompts[0]
    task.cancel()
    FakeClient.instance = None
