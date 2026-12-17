"""Small offline phrase gate. Only activated turns go to cloud transcription."""
from __future__ import annotations

import logging
import os
import queue
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

from ultron_ears import microphone, ultron_enabled
from ultron_stt import _wav

LOG = logging.getLogger("ultron")
FOLLOW = 9.0


class MicFrames:
    """Capture continuously. Blocking WASAPI reads dropped parts of spoken words."""
    def __init__(self):
        self.frames = queue.Queue(maxsize=24)
        self.drops = 0

    def callback(self, audio, count, timing, status):
        if status:
            self.drops += 1
        if self.frames.full():
            try:
                self.frames.get_nowait()
                self.drops += 1
            except queue.Empty:
                pass
        self.frames.put_nowait(audio.copy())

    def read(self, count):
        try:
            frame = self.frames.get(timeout=2)
        except queue.Empty:
            raise TimeoutError("No mic frames for two seconds") from None
        if len(frame) != count:
            raise ValueError("Unexpected microphone block size")
        return frame, False


def level_audio(samples):
    """Raise quiet speech before converting to 16 bit. Leave silence alone."""
    peak = float(np.max(np.abs(samples))) if len(samples) else 0
    if .00025 < peak < .45:
        return samples * min(300., .55 / peak)
    return samples


def keyword(text, confidence, scores):
    """Do not let a weak alternative or a wildcard cancel an entire team."""
    words = text.lower().split()
    if not scores or len(words) != len(scores):
        return None
    if words[-1] == "stop":
        # A plain wake or a negative sample can include stop in its alternatives.
        if confidence >= .70 and min(scores[-2:]) >= .52:
            return "stop"
        return None
    if words[0] != "hey" or confidence < .56 or scores[0] < .60:
        return None
    command = words[-1] == "..."
    name = scores[1:-1] if command else scores[1:]
    if not name or name[-1] < .42:
        return None
    # In a free-form command the cloud also checks the wake prefix. A bare
    # wake immediately opens the mic, so require a clearer match on both parts.
    if not command and len(name) > 1 and min(name) < .40:
        return None
    return "command" if command else "wake"


class PhraseGate:
    """Constrained SAPI grammar. Wildcard audio is never decoded into text here."""
    def __init__(self):
        import clr
        path = next(Path(os.environ["windir"]).glob(
            "Microsoft.NET/assembly/GAC_MSIL/System.Speech/*/System.Speech.dll"))
        clr.AddReference(str(path))
        from System import Array, String, TimeSpan
        from System.Speech.Recognition import Choices, GrammarBuilder, Grammar, SpeechRecognitionEngine
        from System.Globalization import CultureInfo
        cultures = [r.Culture.Name for r in SpeechRecognitionEngine.InstalledRecognizers()]
        culture = CultureInfo("en-GB" if "en-GB" in cultures else "en-US")
        self.engine = SpeechRecognitionEngine(culture)
        names = ["Ultron", "ol tron"]
        wake = ["hey " + n for n in names]
        stop = [prefix + n + end for n in names for prefix in ("", "hey ")
                for end in (" stop",)]
        for label, phrases in (("stop", stop), ("wake", wake), ("start", wake + names)):
            g = GrammarBuilder()
            g.Culture = culture
            g.Append(Choices(Array[String](phrases)))
            if label == "start":
                g.AppendWildcard()
            grammar = Grammar(g)
            grammar.Name = label
            self.engine.LoadGrammar(grammar)
        self.engine.EndSilenceTimeout = TimeSpan.FromMilliseconds(150)
        self.engine.EndSilenceTimeoutAmbiguous = TimeSpan.FromMilliseconds(230)

    def detect(self, audio):
        from System.IO import MemoryStream
        stream = MemoryStream(_wav(level_audio(audio)))
        try:
            self.engine.SetInputToWaveStream(stream)
            result = self.engine.Recognize()
            if result:
                return keyword(str(result.Text), result.Confidence,
                               [word.Confidence for word in result.Words])
            return None
        finally:
            self.engine.SetInputToNull()
            stream.Dispose()


class VoiceLoop(threading.Thread):
    """Single mic owner. Never block capture on the network, speech playback or Hermes."""
    def __init__(self, api):
        super().__init__(daemon=True, name="ultron-voice")
        self.api = api
        self.mode = "idle"
        self.deadline = 0.0
        self.revision = 0
        self.lock = threading.RLock()
        self.gate = None
        self.retry_after = 0.0
        self.changed = threading.Event()
        self.closing = threading.Event()
        self.rearm = 0.0
        self.ready = False
        self.in_phrase = False
        self.echo = ""
        self.interjecting = False

    def chime(self):
        try:
            import winsound
            t = np.arange(1840) / 16000
            envelope = np.sin(np.pi * t / .115) ** 2
            tone = .13 * envelope * np.sin(2 * np.pi * (620 * t + 1450 * t ** 2))
            winsound.PlaySound(_wav(tone), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
            LOG.info("Wake tone played")
        except Exception:
            self.api._js("chime", "wake")

    def shutdown(self):
        self.closing.set()
        self.changed.set()
        if self.is_alive():
            self.join(timeout=.5)

    def _mode(self, mode, seconds=0):
        with self.lock:
            self.revision += 1
            self.in_phrase = self.interjecting = False
            self.echo = ""
            self.mode = mode
            self.deadline = time.monotonic() + seconds
            self.api._recording = mode in ("hold", "manual", "follow")
            self.changed.set()

    def cancel(self):
        self._mode("idle")
        self.rearm = time.monotonic() + .25

    def begin(self, hold=False, follow=False):
        if not ultron_enabled():
            return
        if follow and not (self.api._wake_on and self.api._conversation):
            return
        self._mode("hold" if hold else "follow" if follow else "manual",
                   120 if hold else FOLLOW if follow else 12)
        self.api._state("listening", "your turn" if follow else "listening")

    def finish(self):
        with self.lock:
            if self.mode != "idle":
                self.deadline = 0.0

    def _detect(self, samples):
        if not self.api._wake_on:
            return None
        if self.gate is None and time.monotonic() >= self.retry_after:
            try:
                self.gate = PhraseGate()
                LOG.info("Keyword gate ready")
            except Exception:
                self.retry_after = time.monotonic() + 60
                LOG.exception("Keyword gate unavailable")
                self.api._note("Wake phrases unavailable. Ctrl+Alt+M still works.")
        if self.gate is None or samples is None:
            return None
        return self.gate.detect(samples)

    def _dispatch(self, samples, mode, revision):
        api = self.api
        phrase = self._detect(samples)
        with self.lock:
            if self.closing.is_set() or revision != self.revision or not ultron_enabled():
                return
            if phrase == "stop":
                LOG.info("Stop phrase detected")
                api._command("stop")
                return
            if phrase == "wake" and mode != "hold":
                LOG.info("Wake phrase detected")
                api._conversation = True
                if api._speaking:
                    api._silence()
                self.begin(follow=True)
                api._wake_cue()
                return
            live = self.interjecting or (api._conversation and api._wake_on and
                    (api._running or api._team.busy or api._speaking or api._transcribing))
            woke = mode == "idle" and not live
            if woke and not phrase:
                LOG.info("Wake check %.2fs, no match", len(samples) / 16000)
                return
            if woke:
                api._conversation = True
                LOG.info("Wake with request detected")
            echo = self.echo or (api._speaking_text if api._speaking else "")
            self._mode("idle")
            if live:
                LOG.info("Speech during active turn, playback=%s", bool(echo))
            api._submit_audio(level_audio(samples), woke, echo)

    def _capture(self, stream):
        api = self.api
        floor, power_check = .00018, 0
        report_at, peak, loud_count, frames_read = time.monotonic(), 0., 0, 0
        pre = deque(maxlen=5)
        revision = -1
        self.ready = True
        LOG.info("Shared microphone ready")
        while not self.closing.is_set():
            now = time.monotonic()
            if now > power_check:
                if api._wake_on and self.gate is None:
                    self._detect(None)
                power_check = now + .4
                if not ultron_enabled():
                    api._conversation = False
                    self.cancel()
                    return
            mode = self.mode
            if mode == "idle" and not api._wake_on:
                return
            if self.revision != revision:
                revision = self.revision
                frames, quiet, voiced = [], 0, 0
                pre.clear()
            block, _ = stream.read(800)
            block = block.reshape(-1)
            if revision != self.revision or now < self.rearm:
                continue
            rms = float(np.sqrt(np.mean(block * block)))
            loud = rms > max(.00022, floor * 2.6)
            peak = max(peak, rms)
            loud_count += int(loud)
            frames_read += 1
            if frames_read == 400:
                elapsed = time.monotonic() - report_at
                LOG.info("Mic 20s in %.1fs, max RMS %.1f dB, voiced=%d, drops=%d", elapsed,
                         20 * np.log10(max(peak, 1e-8)), loud_count, getattr(stream, "drops", 0))
                report_at, peak, loud_count, frames_read = time.monotonic(), 0., 0, 0
            if loud and not self.in_phrase:
                self.in_phrase = True
                self.interjecting = bool(api._conversation and api._wake_on and
                                          (api._running or api._team.busy or api._speaking or api._transcribing))
                self.echo = api._speaking_text if api._speaking else ""
            if (mode != "idle" or api._conversation) and api._pill:
                api._pill.set_level(min(1.0, rms * 22))
            if loud or frames or mode == "hold":
                if not frames:
                    frames.extend(pre)
                    pre.clear()
                frames.append(block)
                quiet = 0 if loud else quiet + 1
                voiced += int(loud)
            else:
                floor = .96 * floor + .04 * min(.008, rms)
                pre.append(block)
            timed_out = mode != "idle" and now >= self.deadline
            if mode == "follow" and voiced and self.deadline > 0:
                timed_out = len(frames) >= 900
            busy = api._running or api._team.busy or api._speaking or api._transcribing
            if mode == "idle" and not busy and len(frames) == 100:
                # Bound recognition work when a fan or a video keeps the mic above threshold.
                # A possible command must reach its natural endpoint before dispatch.
                if not self._detect(np.concatenate(frames)):
                    frames = frames[-30:]
                    voiced = 0
                    continue
            if mode == "idle" and busy and len(frames) >= 32 and len(frames) % 10 == 0:
                # A spoken interrupt can overlap a continuous reply from the speakers.
                if self._detect(np.concatenate(frames[-32:])) == "stop" and revision == self.revision:
                    api._command("stop")
                    continue
            cutoff = 12 if self.interjecting else 5 if mode == "idle" and busy else 8 if mode == "idle" else 13
            if not (timed_out or (mode != "hold" and frames and
                                   (quiet >= cutoff or len(frames) >= 600))):
                continue
            if voiced >= 3:
                samples = np.concatenate(frames)
                self._dispatch(samples, mode, revision)
            elif timed_out and revision == self.revision:
                self.cancel()
                api._conversation = False
                if api._running or api._team.busy:
                    api._state("working", "say Hey Ultron")
                else:
                    api._idle()
            self.in_phrase = self.interjecting = False
            self.echo = ""
            frames, quiet, voiced = [], 0, 0

    def run(self):
        import sounddevice as sd
        while not self.closing.is_set():
            self.changed.clear()
            if not ultron_enabled() or (not self.api._wake_on and self.mode == "idle"):
                if not self.api._wake_on and self.gate:
                    self.gate.engine.Dispose()
                    self.gate = None
                self.changed.wait(.6)
                continue
            try:
                self._detect(None)
                frames = MicFrames()
                with microphone(sd, blocksize=800, callback=frames.callback) as device:
                    LOG.info("Mic callback active, device %s", device.device)
                    self._capture(frames)
            except Exception as exc:
                if self.closing.is_set():
                    return
                LOG.exception("Capture failed")
                self.cancel()
                self.api._idle()
                self.api._note(f"Mic unavailable ({type(exc).__name__}). Retrying.")
                time.sleep(4)
            finally:
                self.ready = False
