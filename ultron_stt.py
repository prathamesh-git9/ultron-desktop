"""Speech-to-text for Ultron - online only, nothing heavy runs on this PC.

Engines, tried in order (measured 17 Dec 2026 on 16 Indian-English clips, clean + noisy):
1. ElevenLabs Scribe v2 via Venice  - 2.1 % word errors, 1.7 s, $0.000167 per audio second
2. Whisper Large v3 via Venice      - 6.4 % word errors, 2.0 s, $0.0001 per audio second
3. Groq Whisper, only with a key you saved yourself (keyring "ultron-keys"/"groq").
Offline means no transcription: Ultron says it can't hear you instead of guessing.
"""
from __future__ import annotations

import io
import json
import os
import urllib.request
import uuid
import wave
from pathlib import Path

import numpy as np

VENICE_URL = "https://api.venice.ai/api/v1/audio/transcriptions"
GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
ENGINES = (("scribe", VENICE_URL, "elevenlabs/scribe-v2"),
           ("whisper", VENICE_URL, "openai/whisper-large-v3"),
           ("groq", GROQ_URL, "whisper-large-v3"))
# Whisper reads the prompt as "text that came before", so a plain sentence using the
# names it must spell right beats a word list. Scribe ignores it harmlessly.
PROMPT = ("Hey Ultron, open WhatsApp and send hi to Alex. Check my Gmail, open YouTube. "
          "Open Instagram in Chrome. Search for DevOps jobs.")


def groq_key() -> str:
    """Only a key you gave Ultron: GROQ_API_KEY, or keyring "ultron-keys"/"groq"."""
    if os.environ.get("GROQ_API_KEY"):
        return os.environ["GROQ_API_KEY"]
    try:
        import keyring

        return keyring.get_password("ultron-keys", "groq") or ""
    except Exception:  # noqa: BLE001
        return ""


def venice_key() -> str:
    env = Path(os.environ["LOCALAPPDATA"]) / "hermes" / ".env"
    try:
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("VENICE_API_KEY="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def _wav(audio: np.ndarray, rate: int = 16000) -> bytes:
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _post(url: str, model: str, audio: np.ndarray, key: str, timeout: float) -> str:
    b = uuid.uuid4().hex
    parts = []
    for name, val in (("model", model), ("language", "en"), ("prompt", PROMPT),
                      ("response_format", "json"), ("temperature", "0")):
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{val}\r\n'
                     .encode())
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
                 f"Content-Type: audio/wav\r\n\r\n".encode() + _wav(audio) + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    req = urllib.request.Request(
        url, data=b"".join(parts), method="POST",
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": f"multipart/form-data; boundary={b}",
                 "User-Agent": "ultron-desktop"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read()).get("text", "").strip()


class STT:
    def __init__(self) -> None:
        self.last_engine = ""
        self.last_error = ""

    def transcribe(self, audio: np.ndarray) -> str:
        """Text of the clip, or "" with last_error set when every engine failed."""
        self.last_engine, errors = "", []
        keys = {VENICE_URL: venice_key()}
        for name, url, model in ENGINES:
            if url not in keys:
                keys[url] = groq_key()
            if not keys[url]:
                continue
            try:
                text = _post(url, model, audio, keys[url], 12 if name == "scribe" else 20)
                self.last_engine, self.last_error = name, ""
                return text
            except Exception as e:  # noqa: BLE001  offline / rate-limited: next engine
                errors.append(f"{name}: {e}")
        self.last_error = "; ".join(errors) or "no speech key configured"
        return ""
