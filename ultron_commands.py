"""Ultron's own voice commands: handled instantly in the app, never sent to the AI.

parse("Ultron, pause for 20 minutes") -> ("pause", {"minutes": 20})
parse("open WhatsApp and send hi to Alex") -> None (a normal request)

Only short, exact phrases count, so "pause the music" or "stop the download" still go to
the AI as requests.
"""
from __future__ import annotations

import re

WAKE_WORD = r"(?:ultron|altron|ultra|ultran|ultrone|all\s?tron|alt\s?run)"

NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
           "seven": 7, "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20,
           "twenty five": 25, "thirty": 30, "forty": 40, "forty five": 45, "fifty": 50,
           "sixty": 60, "ninety": 90, "half an": 0.5, "half a": 0.5}
_NUM = r"(?P<n>\d+(?:\.\d+)?|" + "|".join(sorted(NUMBERS, key=len, reverse=True)) + r")"
_UNIT = r"(?P<u>minutes?|mins?|hours?|hrs?)"

COMMANDS: list[tuple[str, str]] = [
    ("end_conversation", r"end conversation|end (?:the )?call|that.s all|goodbye|bye ultron"),
    ("stop", r"stop|stop it|stop that|stop now|stop talking|stop everything|stop working|cancel|"
             r"cancel that|abort|halt|enough|shut up|be quiet|quiet|silence|never ?mind|forget it"),
    ("pause", rf"(?:pause|take a break|sleep|go to sleep|nap)(?: yourself)?"
              rf"(?: for)?(?: {_NUM} {_UNIT})?"),
    ("resume", r"resume|unpause|wake up|come back|turn on|switch on|start again|you can work"),
    ("off", r"turn off|switch off|power off|turn yourself off|go offline|deactivate"),
    ("exit", r"exit|quit|exit everything|quit everything|close everything|close yourself|"
             r"close all|shut down|shutdown|shut yourself down"),
    ("mute", r"mute|be silent|voice off|no voice|text only|stop speaking out loud|don'?t talk"),
    ("unmute", r"unmute|voice on|sound on|speak again|you can talk|talk again|use your voice"),
    ("new_chat", r"new chat|new conversation|start over|fresh start|clear (?:the )?chat|"
                 r"reset(?: the)?(?: chat)?|forget (?:this|that) conversation"),
    ("hide", r"hide|hide yourself|hide the panel|close the panel|close panel|go away|disappear"),
    ("show", r"(?:can you |could you )?open up|open yourself|show|show yourself|show the panel|open the panel|open panel|appear"),
    ("wake_off", r"stop listening|don'?t listen|ears off|wake word off|disable (?:the )?wake word|"
                 r"mic off|microphone off"),
    ("wake_on", r"start listening|ears on|wake word on|enable (?:the )?wake word|mic on|"
                r"microphone on"),
    ("help", r"help|commands|what can you do|what are your commands|list (?:your )?commands|"
             r"show (?:me )?(?:your )?commands"),
    ("status", r"status|what'?s your status|are you (?:on|online|awake)"),
]
_COMPILED = [(name, re.compile(rf"^(?:{pat})$")) for name, pat in COMMANDS]

# Said while Ultron is talking or working: only these may interrupt, and only right after
# the wake word, so its own voice coming back through the mic can't trigger them.
BUSY_OK = {"stop", "pause", "off", "exit", "mute", "hide"}
_BUSY = re.compile(rf"\b{WAKE_WORD}\W+(stop|cancel|abort|halt|enough|shut up|be quiet|quiet|"
                   r"pause|turn off|exit|quit|shut down|mute|hide)\b")

HELP_TEXT = (
    "Say Hey Ultron to talk, Ultron stop to interrupt, goodbye to finish. "
    "While I work, ask what are you doing or set a timer for five minutes. "
    "After a reply, ask another question within nine seconds. "
    "Try use British voice, use Indian voice, use American voice or use female voice. "
    "Ctrl twice for text · Ctrl+Alt+M for the cloud mic · Esc to close. "
    "Press Tab to complete a frequent launch. Use the arrow for history and permissions.\n\n"
    "Try “open insta”, “open Chrome and search Instagram”, “open downloads”, "
    "“search YouTube for piano music”, “open Spotify and calculator”.\n\n"
    "Teach work mode = open VS Code and Gmail. Then say “work mode”. "
    "Use “my shortcuts”, “forget shortcut work mode”, “clear launch history” or "
    "“stop learning shortcuts”.\n\nStop, pause for 20 minutes, resume, turn off, exit, "
    "mute, unmute, new chat, hide, status."
)


def normalise(text: str) -> str:
    t = (text or "").lower().replace("’", "'")
    t = re.sub(r"[^\w\s']", " ", t)
    t = re.sub(rf"^\s*(?:hey|hi|hay|ok|okay|yo|hello)\s+", "", t)
    t = re.sub(rf"^\s*{WAKE_WORD}\b", " ", t)
    t = re.sub(r"\b(?:please|right now|ultron|thanks|thank you)\b", " ", t)
    return " ".join(t.split())


def _minutes(m: re.Match) -> float:
    n = m.group("n") if "n" in m.groupdict() else None
    if not n:
        return 30.0
    val = float(n) if n[0].isdigit() else float(NUMBERS[n])
    unit = m.group("u") or "minutes"
    return val * 60 if unit.startswith("h") else val


def parse(text: str) -> tuple[str, dict] | None:
    if re.fullmatch(r"(?:please )?open ultron[.!? ]*", text.strip(), re.I):
        return "show", {}
    t = normalise(text)
    if not t or len(t.split()) > 6:
        return None
    for name, rx in _COMPILED:
        m = rx.match(t)
        if m:
            if name == "pause":
                return "pause", {"minutes": max(1.0, min(_minutes(m), 24 * 60))}
            return name, {}
    return None


def parse_busy(heard: str, speaking: str = "") -> tuple[str, dict] | None:
    """A command shouted over Ultron while it talks or works, e.g. "Ultron, stop!".
    Ignored when the same words are part of what Ultron itself is saying."""
    low = (heard or "").lower()
    m = _BUSY.search(low)
    if not m:
        return None
    echo = _BUSY.search((speaking or "").lower())
    if echo and echo.group(1) == m.group(1):  # Ultron's own "...Ultron. Stop..." coming back
        return None
    word = m.group(1)
    name = {"cancel": "stop", "abort": "stop", "halt": "stop", "enough": "stop",
            "shut up": "stop", "be quiet": "stop", "quiet": "stop", "turn off": "off",
            "quit": "exit", "shut down": "exit"}.get(word, word)
    if name == "pause":
        rest = parse("pause " + low[m.end():].strip()[:40])
        return rest if rest and rest[0] == "pause" else ("pause", {"minutes": 30.0})
    return (name, {}) if name in BUSY_OK else None
