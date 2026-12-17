"""Local, whole-request shortcuts. A miss belongs to Hermes, including mixed requests."""
from __future__ import annotations

import ctypes
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote, quote_plus

from ultron_commands import WAKE_WORD, parse


SITES = {
    "agent vault": "www.getagentbrowser.com",
    "instagram": "www.instagram.com", "youtube": "www.youtube.com", "gmail": "mail.google.com",
    "google": "www.google.com", "whatsapp web": "web.whatsapp.com", "github": "github.com",
    "linkedin": "www.linkedin.com", "reddit": "www.reddit.com", "facebook": "www.facebook.com",
    "x": "x.com", "chatgpt": "chatgpt.com", "netflix": "www.netflix.com",
    "google drive": "drive.google.com", "google maps": "maps.google.com",
    "google calendar": "calendar.google.com", "spotify web": "open.spotify.com",
    "amazon": "www.amazon.ie", "outlook web": "outlook.live.com", "claude": "claude.ai",
}
APPS = {
    "chrome": "chrome.exe", "edge": "msedge.exe", "firefox": "firefox.exe",
    "brave": "brave.exe", "whatsapp": "whatsapp:", "spotify": "spotify:",
    "calculator": "calc.exe", "paint": "mspaint.exe", "notepad": "notepad.exe",
    "file explorer": "explorer.exe", "settings": "ms-settings:", "task manager": "taskmgr.exe",
    "bluetooth settings": "ms-settings:bluetooth", "wifi settings": "ms-settings:network-wifi",
    "sound settings": "ms-settings:sound", "display settings": "ms-settings:display",
    "store": "ms-windows-store:", "camera": "microsoft.windows.camera:",
    "snipping tool": "ms-screenclip:", "word": "winword.exe", "excel": "excel.exe",
    "powerpoint": "powerpnt.exe", "outlook": "outlook.exe",
}
PLACES = {"downloads": "Downloads", "documents": "Personal", "desktop": "Desktop",
          "pictures": "My Pictures", "videos": "My Video", "music": "My Music",
          "this pc": "MyComputerFolder", "recycle bin": "RecycleBinFolder"}
ALIASES = {
    "insta": "instagram", "ig": "instagram", "insta gram": "instagram", "yt": "youtube",
    "you tube": "youtube", "what's app": "whatsapp", "whats app": "whatsapp",
    "what s app": "whatsapp", "what app": "whatsapp", "wa": "whatsapp", "whats app web": "whatsapp web",
    "google chrome": "chrome", "microsoft edge": "edge", "calc": "calculator",
    "explorer": "file explorer", "files": "file explorer", "maps": "google maps",
    "vs code": "visual studio code", "vscode": "visual studio code", "chat gpt": "chatgpt",
    "g mail": "gmail", "git hub": "github", "twitter": "x", "download folder": "downloads",
    "my computer": "this pc", "email": "gmail", "mail": "gmail", "obs": "obs studio", "zoom": "zoom workplace",
}
BROWSER = r"(?:(?:google )?chrome|(?:microsoft )?edge|firefox|brave)"
OPEN = r"(?:open(?: up)?|launch|start|go to|bring up|pull up|take me to)"
SEARCH = {"google": "https://www.google.com/search?q=",
          "youtube": "https://www.youtube.com/results?search_query=",
          "maps": "https://www.google.com/maps/search/?api=1&query=",
          "github": "https://github.com/search?q="}
MEDIA = {"play pause": 0xB3, "next song": 0xB0, "next track": 0xB0, "previous song": 0xB1,
         "previous track": 0xB1, "volume up": 0xAF, "volume down": 0xAE}
MULTI = re.compile(r"(?:[;\n]|\b(?:then|after that|and (?:send|tell|find|buy|write|post|click|log|apply|make|create|email|draft|contact|connect|submit|"
                   r"summarize|summarise|download|play|show|give|check|message|email|read|"
                   r"delete|open|search|go|look|type|close|run|get|book|order|report))\b)", re.I)
LOCAL_SEARCH = re.compile(r"(?:(?:find|search for|search) (?:files?|folders?) (?:named |called |for )?"
                          r"|search (?:my |this )?(?:pc|computer|files) for )(.+)", re.I)
PRIVATE_SEARCH = re.compile(r"\b(?:my (?:pc|computer|drive|files|downloads|emails?|messages|contacts|"
                            r"inbox|calendar|documents)|whatsapp|passwords?|api keys?|private key)\b", re.I)


def clean(text: str) -> str:
    s = " ".join(text.strip().replace("’", "'").split())
    s = re.sub(rf"^(?:(?:hey|hi|ok|okay|yo)[, ]+)?{WAKE_WORD}\b[,! ]*", "", s, flags=re.I)
    s = re.sub(r"^(?:please[, ]+)?(?:(?:can|could|would) you (?:please )?)?", "", s, flags=re.I)
    if s.endswith("?") and re.search(r"\b(?:can|could|would) you\b", text, re.I):
        s = s[:-1]
    return re.sub(r"[, ]+please[.!?]*$", "", s, flags=re.I).rstrip(".!")


def canonical(name: str) -> str:
    name = name.lower().strip()
    return ALIASES.get(name, name)


def instant_answer(text):
    """Deliberately small grammar. No expression interpreter or executable input."""
    if len(text) > 160:
        return None
    s = clean(text).lower().rstrip("?!. ")
    s = re.sub(r"^(?:what(?:'s| is)|tell me|calculate|work out|how much is) ", "", s)
    if s in ("are you there", "are you listening", "can you hear me", "hello", "hey", "hi"):
        return "I'm here. What can I do for you?"
    if s in ("time", "the time", "time now", "the time now", "time is it", "current time"):
        return datetime.now().strftime("%H:%M")
    if s in ("date", "today's date", "the date", "the date today", "day is it", "day is it today"):
        return datetime.now().strftime("%A, %d %B %Y")
    s = re.sub(r"[.,]? (?:please )?(?:reply (?:with )?only (?:with )?(?:the )?number|"
               r"just the number|reply with only the number)$", "", s)
    number = r"([+-]?\d{1,12}(?:\.\d{1,8})?)"
    operator = r"(\+|-|x|×|\*|÷|/|plus|minus|times|multiplied by|divided by|% of|percent of)"
    match = re.fullmatch(number + r" *" + operator + r" *" + number, s)
    if not match:
        return None
    a, b = Decimal(match[1]), Decimal(match[3])
    op = match[2]
    if op in ("+", "plus"):
        value = a + b
    elif op in ("-", "minus"):
        value = a - b
    elif op in ("/", "÷", "divided by"):
        if not b:
            return "Division by zero is undefined."
        value = a / b
    elif op in ("% of", "percent of"):
        value = a * b / 100
    else:
        value = a * b
    result = format(value, "f")
    return result.rstrip("0").rstrip(".") if "." in result else result


def start_apps() -> dict[str, str]:
    """Only enumerate the two Start menu folders, never crawl drives or query PowerShell."""
    links = {}
    for base in ("PROGRAMDATA", "APPDATA"):
        if not os.environ.get(base):
            continue
        folder = Path(os.environ[base]) / "Microsoft/Windows/Start Menu/Programs"
        for root, _, files in os.walk(folder):
            for file in files:
                name = file[:-4].lower()
                if file.lower().endswith(".lnk") and not re.search(
                    r"\b(uninstall|remove|delete|setup|install|installer|reset|update|repair|ultron|"
                    r"prompt|terminal|cmd|powershell|bash|console|wsl|python|run|shutdown|restart)\b", name
                ):
                    links[name] = str(Path(root) / file)
    return links


@dataclass(frozen=True)
class Action:
    name: str
    target: str
    browser: str = ""
    remember: bool = True


def launch(a: Action) -> None:
    """ShellExecute takes a URL as data. No command interpreter or helper console."""
    if a.target == "media":
        vk = MEDIA[a.name]
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
    elif a.browser:
        os.startfile(APPS[a.browser], arguments=a.target)
    else:
        try:
            os.startfile(a.target)
        except OSError:
            if a.name not in ("whatsapp", "spotify"):
                raise
            os.startfile("https://" + SITES[a.name + " web"] + "/")


class Quick:
    """Only app names, counts and explicitly taught launcher groups go to disk."""
    def __init__(self, path: Path, links=None):
        self.path = path
        self.links = links
        self.lock = threading.RLock()
        self.groups, self.counts, self.browsers = {}, {}, {}
        self.last = ()
        self.learning = True
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.learning = data.get("learning") is not False
            self.browsers = {k: v for k, v in data.get("browsers", {}).items()
                             if k in SITES and isinstance(v, str) and re.fullmatch(BROWSER, v) and v in APPS}
            for key, names in data["groups"].items():
                if (isinstance(key, str) and isinstance(names, list) and 1 <= len(names) <= 6
                        and all(isinstance(n, str) for n in names)):
                    self.groups[key] = names
            self.counts = {k: v for k, v in data["counts"].items() if type(v) is int and v > 0}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    def _save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(groups=self.groups, counts=self.counts, browsers=self.browsers,
                                       learning=self.learning)), encoding="utf-8")
        tmp.replace(self.path)

    def suggestions(self):
        with self.lock:
            return ["open " + k for k in sorted(dict.fromkeys([*self.groups, *self.counts]),
                    key=lambda n: -self.counts.get(n, 0))][:12]

    def record(self, name):
        with self.lock:
            if not self.learning:
                return
            self.counts[name] = self.counts.get(name, 0) + 1
            if len(self.counts) > 64:
                del self.counts[min(self.counts, key=self.counts.get)]
            self._save()

    def _one(self, name, browser=""):
        key = canonical(name)
        if key in SITES or (browser and key in ("whatsapp", "spotify")):
            domain = SITES.get(key) or SITES[key + " web"]
            return Action(key, "https://" + domain + "/", browser or self.browsers.get(key, ""))
        if re.fullmatch(r"(?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,24}/?", key):
            return Action(key, key if "://" in key else "https://" + key, browser, False)
        if browser:
            return None
        if key in PLACES:
            return Action(key, "shell:" + PLACES[key])
        if key in APPS:
            return Action(key, APPS[key])
        if self.links is None:
            self.links = start_apps()
        link = self.links.get(key)
        if not link and len(key) >= 5:
            matches = [v for k, v in self.links.items()
                       if k.startswith(key + " ") and re.fullmatch(r"[\d. -]+", k[len(key):])]
            if len(matches) == 1:
                link = matches[0]
        if link:
            return Action(key, link)
        return None

    def _targets(self, raw, browser=""):
        one = self._one(raw, browser)
        if one:
            return [one]
        parts = re.split(r"(?:,\s*(?:and )?|\s+and\s+)(?:open )?", raw, flags=re.I)
        if 2 <= len(parts) <= 6:
            items = [self._one(s, browser) for s in parts]
            if all(items):
                return items
        return None

    def manage(self, text):
        """Only explicit instruction changes shortcuts. Never store commands or searches."""
        s = clean(text).lower()
        with self.lock:
            if s in ("my shortcuts", "list shortcuts", "show shortcuts", "what have you learned"):
                lines = [f"{k} → {', '.join(v)}" for k, v in self.groups.items()]
                lines += [f"{k} → {v}" for k, v in self.browsers.items()]
                if self.counts:
                    lines.append("Frequent launches · " + ", ".join(sorted(self.counts, key=self.counts.get,
                                                                           reverse=True)[:6]))
                return "\n".join(lines) or (
                    "Teach a shortcut with “teach work mode = open chrome and gmail”.")
            pref = re.fullmatch(rf"(?:always |from now on,? )?use ({BROWSER}) for (.+)", s)
            rev = re.fullmatch(rf"(?:always|from now on,?) open (.+) (?:in|with|on) ({BROWSER})", s)
            if pref or rev:
                key, browser = (canonical(pref[2]), canonical(pref[1])) if pref else (
                    canonical(rev[1]), canonical(rev[2]))
                if key in SITES:
                    self.browsers[key] = browser
                    self._save()
                    return f"I’ll open {key} in {browser}."
            if s in ("stop learning shortcuts", "start learning shortcuts", "clear launch history"):
                if s == "clear launch history":
                    self.counts.clear()
                    self.last = ()
                    msg = "Cleared launch counts."
                else:
                    self.learning = s.startswith("start")
                    msg = "Launch learning " + ("on." if self.learning else "off.")
                self._save()
                return msg
            if s.startswith("forget shortcut "):
                key = canonical(s.removeprefix("forget shortcut ").strip())
                self.groups.pop(key, None)
                self.counts.pop(key, None)
                self.browsers.pop(key, None)
                self._save()
                return f"Forgot shortcut “{key}”."
            m = (re.fullmatch(r"(?:teach|learn|remember)(?: that)? (.+?)\s*(?:=| means | to )\s*(.+)", s)
                 or re.fullmatch(r"(?:when i say |(?:no,? )?by )(.+?)(?:, | i mean | )(open .+)", s))
            if not m:
                return None
            key, raw = m.groups()
            opened = re.fullmatch(OPEN + r" (.+)", raw)
            if not opened and "=" not in s and not s.startswith("teach "):
                return None
            if (not re.fullmatch(r"[\w -]{1,36}", key) or parse(key) or self._one(key)
                    or re.match(OPEN + r"\b|(?:search|send|delete|forget|run|teach|learn|remember)\b", key)):
                return "Choose a short, unused shortcut name."
            items = self._targets(opened[1] if opened else raw)
            if not items or not all(a.remember for a in items):
                return "Use up to six known apps, folders or sites, like “teach work = open chrome and gmail”."
            self.groups[key] = [a.name for a in items]
            self._save()
            return f"Learned “{key}” → " + ", ".join(self.groups[key])

    def plan(self, text: str):
        if len(text) > 1024 or any(c in text for c in "\r\n\0"):
            return None
        s = clean(text)
        if not MULTI.search(s):
            local = LOCAL_SEARCH.fullmatch(s)
            if local:
                return [Action("PC search", "search-ms:query=" + quote(local[1], safe=""), remember=False)]
        if self.last:
            if s.lower() in ("open that again", "open it again", "launch it again"):
                return list(self.last)
            again = re.fullmatch(rf"(?:no,? )?(?:open |do )?(?:it |that )?(?:in|on|using) ({BROWSER})(?: instead)?", s, re.I)
            if again and len(self.last) == 1 and self.last[0].target.startswith("https://"):
                last = self.last[0]
                return [Action(last.name, last.target, canonical(again[1]), last.remember)]
        if s.lower() in MEDIA:
            return [Action(s.lower(), "media", remember=False)]
        browser = ""
        m = re.fullmatch(OPEN + rf" ({BROWSER}),? (?:and |then )?((?:search|google|open|go to|look up) .+)", s, re.I)
        if m:
            browser, s = canonical(m[1]), m[2]
        else:
            m = re.fullmatch(rf"(.+) (?:in|on|using|with) ({BROWSER})", s, re.I)
            if m:
                s, browser = m[1], canonical(m[2])
        if (not MULTI.search(s) and not PRIVATE_SEARCH.search(s)
                and not re.search(r"\b(?:recruit\w*|recuter|vacancies|job openings?|apply|applications?|"
                                  r"send (?:a |an )?(?:message|email)|my cv|make (?:a |my )?cv)\b", s, re.I)):
            query = re.fullmatch(r"(?:(?:open )?(google|youtube|maps|github) (?:and )?search(?: for)?|"
                                 r"search (google|youtube|maps|github) for|search(?: for)?|google|look up) (.+)", s, re.I)
            if query and not re.match(r"(?:search|look up) (?:in|on|my|this|the (?:pc|computer))\b", s, re.I):
                engine = (query[1] or query[2] or "google").lower()
                term = query[3]
                suffix = re.fullmatch(r"(.+) on (youtube|maps|github|google)", term, re.I)
                if suffix:
                    term, engine = suffix[1], suffix[2].lower()
                return [Action(engine + " search", SEARCH[engine] + quote_plus(term), browser, False)]
        m = re.fullmatch(OPEN + r" (.+)", s, re.I)
        key = (m[1] if m else s).lower()
        if not browser and key in self.groups:
            actions = [self._one(n) for n in self.groups[key]]
            return actions if all(actions) else None
        if not m and not browser:
            return None
        key = re.sub(r"^(?:the |my )", "", key)
        if canonical(key) not in APPS:
            key = re.sub(r" (?:app|website|folder|for me)$", "", key)
        if not browser and re.fullmatch(r"[a-z]:[\\/][^:*?\"<>|]*", key) and Path(key).is_dir():
            return [Action("folder", key, remember=False)]
        return self._targets(key, browser)

    def execute(self, text, actions, opener=launch):
        """Return a short taskbar receipt. A partial failure must never replay the group."""
        started = time.perf_counter()
        done = []
        for action in actions:
            try:
                opener(action)
            except (OSError, ValueError) as e:
                previous = "Requested " + ", ".join(done) + ". " if done else ""
                return previous + f"Couldn't open {action.browser or action.name}. {e}"
            done.append(action.name)
        self.last = tuple(actions)
        ms = round(1000 * (time.perf_counter() - started))
        key = re.sub("^" + OPEN + " ", "", clean(text).lower())
        name = key if key in self.groups else actions[0].name if len(actions) == 1 else None
        if name and all(a.remember for a in actions):
            try:
                self.record(name)
            except OSError:
                return "Requested " + ", ".join(done) + ". Couldn’t save learning."
        return f"{', '.join(done)} · dispatched in {ms} ms"
