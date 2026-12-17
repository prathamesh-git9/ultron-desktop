"""Prepare WhatsApp's contact search. Never select a chat or press Send here."""
import os
import re
import time

from ultron_quick import clean

_NAME = r"([^\W\d_][^\W\d_'-]*(?:[ '-][^\W\d_]+){0,4}?)"
_WA = r"what'?s ?app"
_OPEN = rf"(?:open(?: up)? |launch ){_WA}[, ]+(?:(?:and )?then |and )?"
_PATTERNS = [
    rf"{_OPEN}(?:search(?: for)?|find|look up) {_NAME}(?:[, ]+(?:and |then )?(?:send|say|message|text)\b.+)?",
    rf"{_OPEN}(?:send|say) .{{1,180}}? to {_NAME}",
    rf"(?:send|say) .{{1,180}}? to {_NAME} (?:on|via|using) {_WA}",
    rf"{_WA} {_NAME} (?:saying|and say|and send|with the message) .+",
]
_CORRECTION = rf"(?:it'?s|i meant|his name is|her name is|no,? i said) {_NAME}"


def contact(text, follow=False):
    if len(text) > 320 or any(c in text for c in "\r\n;"):
        return None
    s = clean(text)
    for pattern in _PATTERNS + ([_CORRECTION, rf"(?:send|say) .{{1,180}}? to {_NAME}"] if follow else []):
        m = re.fullmatch(pattern, s, re.I)
        if m and len(m[1]) <= 64 and not re.search(
                r"\b(?:and|or|then|also|send|say|him|her|them|group|it|via|on|to|my|in|the|"
                r"using|please|email|message|text|whatsapp|instead|don't)\b", m[1], re.I):
            return m[1]
    return None


def prepare(name, cancelled):
    """Use the verified desktop app and search field only. Fall back on unsupported UIs."""
    import ultron_pc as pc
    def windows():
        return [w for w in pc._windows() if w["process"].lower() in ("whatsapp.exe", "whatsapp.root.exe")]
    if cancelled():
        return False
    matches = windows()
    if not matches:
        os.startfile("whatsapp:")
        deadline = time.monotonic() + 2.5
        while not matches and not cancelled() and time.monotonic() < deadline:
            time.sleep(.1)
            matches = windows()
    if len(matches) != 1 or cancelled():
        return False
    hwnd = matches[0]["hwnd"]
    auto = pc._auto()
    with auto.UIAutomationInitializerInThread():
        if cancelled() or not pc._focus(hwnd) or cancelled():
            return False
        pc._press_combo("ctrl+f")
        for _ in range(8):
            if cancelled() or pc.user32.GetForegroundWindow() != hwnd:
                return False
            field = auto.GetFocusedControl()
            if field and search_field(field):
                # Write to this specific UIA element, never simulate typing in a chat.
                pattern = field.GetValuePattern()
                if not pattern or pattern.IsReadOnly or cancelled() or not field.HasKeyboardFocus:
                    return False
                pattern.SetValue(name)
                return pattern.Value.strip().casefold() == name.casefold()
            time.sleep(.06)
    return False


def search_field(field):
    if field.IsPassword or field.IsOffscreen or field.ControlTypeName != "EditControl":
        return False
    for _ in range(4):
        if field.Name.strip().lower() in {"search or start a new chat", "search chats", "search chats and contacts"}:
            return True
        field = field.GetParentControl()
        if not field:
            break
    return False
