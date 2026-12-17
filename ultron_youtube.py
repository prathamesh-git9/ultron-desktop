"""Short, cancellable path for a single requested YouTube video."""
import http.client
import re
import time
from urllib.parse import quote_plus
from urllib.request import Request, urlopen

from ultron_quick import BROWSER, MULTI, canonical, clean


def parse(text):
    if len(text) > 250 or any(c in text for c in "\r\n\0"):
        return None
    s = clean(text)
    m = re.fullmatch(rf"(?:(?:open|launch) (?:up )?(?:a )?(?:new )?({BROWSER})"
                     rf"(?: tab)?[, ]+(?:(?:and|then) )?)?play (.+?) on you ?tube"
                     rf"(?: (?:in|using|on) ({BROWSER}))?", s, re.I)
    if not m or (m[1] and m[3]) or MULTI.search(m[2]):
        return None
    if re.search(r"\b(?:my|private|history|password|inbox|playlist|subscription|saved|liked|"
                 r"it|that|them|this|previous|last video|first result)\b", m[2], re.I):
        return None
    return m[2], canonical(m[1] or m[3] or "")


def lookup(query, cancelled):
    """Use only regular video results. On consent pages or changed markup show the search."""
    url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
    search = ("Opened YouTube search results. Playback is unverified.", url)
    if cancelled():
        return search
    start = time.monotonic()
    try:
        req = Request(url, headers={"Accept-Language": "en", "User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=2.5) as r:
            data = b""
            while len(data) < 1_500_000 and time.monotonic() - start < 3 and not cancelled():
                chunk = r.read(65536)
                if not chunk:
                    break
                data += chunk
                match = re.search(rb'"videoRenderer"\s*:\s*\{\s*"videoId"\s*:\s*"([\w-]{11})"', data)
                if match:
                    return ("Opened the first video result. Playback depends on your browser.",
                            "https://www.youtube.com/watch?v=" + match[1].decode("ascii"))
    except (OSError, ValueError, http.client.HTTPException):
        pass
    return search
