"""Clear browser intents that skip the model: "open youtube", "search amazon for usb-c cables".

The whole message has to be the intent; anything that asks for more ("…and tell me the
cheapest") goes to Claude as before. Design: DESIGN.md → `app/browser_shortcuts.py`.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from urllib.parse import quote_plus, urlsplit

from . import macos
from .config import BRIGHTSPACE_ICS_URL

# name → (home, search template or None). Aliases map onto these names.
SITES: dict[str, tuple[str, str | None]] = {
    "youtube": ("https://www.youtube.com/", "https://www.youtube.com/results?search_query={q}"),
    "google": ("https://www.google.com/", "https://www.google.com/search?q={q}"),
    "amazon": ("https://www.amazon.com/", "https://www.amazon.com/s?k={q}"),
    "wikipedia": ("https://en.wikipedia.org/", "https://en.wikipedia.org/w/index.php?search={q}"),
    "google maps": ("https://www.google.com/maps", "https://www.google.com/maps/search/{q}"),
    "google images": ("https://images.google.com/", "https://www.google.com/search?tbm=isch&q={q}"),
    "google drive": ("https://drive.google.com/", "https://drive.google.com/drive/search?q={q}"),
    "google docs": ("https://docs.google.com/", None),
    "google calendar": ("https://calendar.google.com/", None),
    "gmail": ("https://mail.google.com/", "https://mail.google.com/mail/u/0/#search/{q}"),
    "github": ("https://github.com/", "https://github.com/search?q={q}"),
    "reddit": ("https://www.reddit.com/", "https://www.reddit.com/search/?q={q}"),
    "spotify": ("https://open.spotify.com/", "https://open.spotify.com/search/{q}"),
    "netflix": ("https://www.netflix.com/", "https://www.netflix.com/search?q={q}"),
    "ebay": ("https://www.ebay.com/", "https://www.ebay.com/sch/i.html?_nkw={q}"),
    "imdb": ("https://www.imdb.com/", "https://www.imdb.com/find/?q={q}"),
    "yelp": ("https://www.yelp.com/", "https://www.yelp.com/search?find_desc={q}"),
    "twitter": ("https://x.com/", "https://x.com/search?q={q}"),
    "linkedin": ("https://www.linkedin.com/", "https://www.linkedin.com/search/results/all/?keywords={q}"),
    "duckduckgo": ("https://duckduckgo.com/", "https://duckduckgo.com/?q={q}"),
    "gradescope": ("https://www.gradescope.com/", None),
    "chatgpt": ("https://chatgpt.com/", None),
    "claude": ("https://claude.ai/", None),
}
# The school's Brightspace host, read off the calendar feed rather than named here.
if _bs := re.match(r"https://[^/]+/", BRIGHTSPACE_ICS_URL or ""):
    SITES["brightspace"] = (_bs.group(0), None)
ALIASES = {
    "yt": "youtube", "maps": "google maps", "x": "twitter", "drive": "google drive",
    "docs": "google docs", "calendar": "google calendar", "wiki": "wikipedia",
    "images": "google images", "google image": "google images", "ddg": "duckduckgo",
    "the youtube": "youtube",
}
# Longest first, so "google maps" wins over "google".
_NAMES = sorted([*SITES, *ALIASES], key=len, reverse=True)
_SITE = "(?P<site>" + "|".join(re.escape(n) for n in _NAMES) + ")"
DISPLAY = {"youtube": "YouTube", "github": "GitHub", "imdb": "IMDb", "linkedin": "LinkedIn",
           "duckduckgo": "DuckDuckGo", "chatgpt": "ChatGPT", "ebay": "eBay", "twitter": "X"}
# A bare domain needs a web TLD: "open notes.md" is a file, not https://notes.md.
_TLDS = ("com|org|net|edu|gov|io|ai|dev|app|co|me|tv|us|uk|ca|de|fr|jp|xyz|so|gg|fm|ly|sh|to|"
         "info|biz|site|tech|news|page|link|blog|shop|store")
_DOMAIN = (rf"(?P<domain>https?://\S+|(?:[a-z0-9-]+\.)+(?:{_TLDS})(?::\d+)?(?:/\S*)?)")
_OPEN = r"(?:open(?: up)?|go to|goto|pull up|bring up|launch|take me to|navigate to)"
_SEARCH = r"(?:search|look up|lookup|find)"
_PLEASE = r"(?:(?:please|pls|hey kestrel|kestrel|can you|could you)[ ,]+)*"

PATTERNS = [
    re.compile(rf"^{_PLEASE}{_OPEN} (?:the )?{_SITE}(?: website| site| app)?$"),
    re.compile(rf"^{_PLEASE}{_OPEN} {_DOMAIN}$"),
    re.compile(rf"^{_PLEASE}{_SEARCH} {_SITE} for (?P<q>.+)$"),
    re.compile(rf"^{_PLEASE}{_SEARCH} (?:for )?(?P<q>.+?) on {_SITE}$"),
    re.compile(rf"^{_PLEASE}{_OPEN} {_SITE} and search(?: for)? (?P<q>.+)$"),
    re.compile(rf"^{_PLEASE}(?P<site>google|youtube) (?P<q>.+)$"),
]
# A query that carries a second job is a request for Claude, not a URL.
_MORE = re.compile(r"\b(?:and|then|&)\s+(?:then\s+)?(?:tell|show|give|find|pick|choose|summari[sz]e|"
                   r"read|click|buy|order|add|send|compare|check|open|play|watch|let|list|"
                   r"get|book|reply|email|text|save|download|explain|which|what)\b|\b(?:then|after that)\b")
# "search amazon for it" leans on the conversation, which only the model has.
_VAGUE = {"it", "that", "this", "them", "those", "these", "one", "the same", "the same thing", "that one"}
MAX_CHARS = 140


@dataclass(frozen=True)
class Shortcut:
    url: str
    label: str          # what the console says it did
    name: str = ""      # the site, or the host for a typed domain: what its timings group under


def _site(name: str) -> str:
    return ALIASES.get(name, name)


def _name(site: str) -> str:
    return DISPLAY.get(site) or site.title()


def match(text: str) -> Shortcut | None:
    """The URL a message asks to open, or None when it needs the model."""
    t = (text or "").strip()
    if not t or len(t) > MAX_CHARS or "\n" in t:
        return None
    t = re.sub(r"\s+", " ", t.lower()).rstrip(" .!?")
    t = re.sub(r"\s+(?:for me|please|pls|thanks|thank you)$", "", t)
    for pat in PATTERNS:
        m = pat.match(t)
        if not m:
            continue
        groups = m.groupdict()
        if groups.get("domain"):
            url = _cased(groups["domain"], text)
            if not url.startswith(("http://", "https://")):
                url = "https://" + url
            return Shortcut(url, f"Opened {url}", urlsplit(url).hostname or url)
        site = _site(groups["site"])
        home, search = SITES[site]
        q = (groups.get("q") or "").strip().strip("\"'“”")
        if not q:
            return Shortcut(home, f"Opened {_name(site)}", site)
        # "google maps" is the site, not a search for "maps".
        if site == "google" and _site(f"google {q}") in SITES:
            site = _site(f"google {q}")
            return Shortcut(SITES[site][0], f"Opened {_name(site)}", site)
        if search is None or _MORE.search(q) or q in _VAGUE:
            return None
        q = _cased(q, text)
        return Shortcut(search.format(q=quote_plus(q)), f'Searched {_name(site)} for "{q}"', site)
    return None


def _cased(fragment: str, text: str) -> str:
    """`fragment` as the user typed it (matching ran on lowercase; a path or a name keeps its case)."""
    found = re.search(re.escape(fragment).replace(r"\ ", r"\s+"), text, re.I)
    return found.group(0) if found else fragment


def run(shortcut: Shortcut) -> int:
    """Open it in Chrome (the default browser if Chrome won't take it); returns elapsed ms."""
    start = time.monotonic()
    try:
        macos.open_url(shortcut.url, app="Google Chrome")
    except RuntimeError:
        macos.open_url(shortcut.url)
    return int((time.monotonic() - start) * 1000)
