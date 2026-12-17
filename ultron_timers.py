"""Small independent countdowns for hands-free use, even during a desktop task."""
import math
import re
import threading
import time

WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4,
         "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
         "fifteen": 15, "twenty": 20, "thirty": 30, "forty five": 45, "sixty": 60}
NUMBER = r"(\d{1,4}|" + "|".join(WORDS) + ")"
DURATION = NUMBER + r"[ -](seconds?|secs?|minutes?|mins?|hours?|hrs?)"
SET = re.compile(rf"(?:set|start) (?:a |an )?(?:timer for {DURATION}|{DURATION} timer)", re.I)


def duration(seconds):
    result = []
    for scale, unit in ((3600, "hour"), (60, "minute"), (1, "second")):
        n, seconds = divmod(seconds, scale)
        if n:
            result.append(f"{n} {unit}" + ("s" if n != 1 else ""))
    return " ".join(result) or "0 seconds"


class Countdowns:
    def __init__(self, alert):
        self.alert = alert
        self.lock = threading.RLock()
        self.pending = {}

    def _finished(self, key):
        with self.lock:
            if key not in self.pending:
                return
            _, _, seconds = self.pending.pop(key)
        self.alert(f"Your {duration(seconds)} timer is done.")

    def handle(self, text):
        s = re.sub(r"^(?:(?:can you|could you|please|hey ultron)[, ]+)*", "",
                   text.lower().strip().rstrip(".!? "))
        with self.lock:
            if s in {"how much time is left", "time left on my timer", "check timer", "check timers",
                     "how much time is left on the timer", "how much time is left on my timer",
                     "timer status", "cancel timer", "cancel the timer", "cancel all timers"}:
                if not self.pending:
                    return "No timers are running."
                by_deadline = sorted(self.pending, key=lambda key: self.pending[key][0])
                if s.startswith("cancel"):
                    for key in by_deadline if "all" in s else by_deadline[:1]:
                        self.pending.pop(key)[1].cancel()
                    return "All timers cancelled." if "all" in s else "Next timer cancelled."
                return "Time left, " + ", ".join(duration(max(0, math.ceil(
                    self.pending[k][0] - time.monotonic()))) for k in by_deadline) + "."
            match = SET.fullmatch(s)
            if not match:
                return None
            value, unit = match.groups()[:2] if match[1] else match.groups()[2:]
            seconds = (int(value) if value.isdigit() else WORDS[value]) * {"s": 1, "m": 60, "h": 3600}[unit[0]]
            if not 1 <= seconds <= 86400:
                return "Choose between one second and 24 hours."
            if len(self.pending) >= 8:
                return "Eight timers are running. Cancel a timer first."
            key = object()
            timer = threading.Timer(seconds, self._finished, args=(key,))
            timer.daemon = True
            self.pending[key] = (time.monotonic() + seconds, timer, seconds)
            timer.start()
            return f"Timer set for {duration(seconds)}."
