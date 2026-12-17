"""Natural cloud voice, shared by the taskbar and Hermes command TTS."""
from __future__ import annotations

import asyncio
import os
import re
import sys
from pathlib import Path

VOICES = {"british": "en-GB-RyanNeural", "american": "en-US-AndrewNeural",
          "indian": "en-IN-PrabhatNeural", "female": "en-GB-SoniaNeural"}
VOICE = os.environ.get("ULTRON_VOICE") or VOICES["british"]


def spoken_text(text):
    text = re.sub(r"\x60{3}.*?\x60{3}", "The code is in the conversation.", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "the link in chat", text)
    text = re.sub(r"[*#\x60_>|]", "", text)
    text = " ".join(text.split())
    if len(text) > 720:
        end = text.rfind(". ", 200, 680)
        text = (text[:end+1] if end > 0 else text[:650].rsplit(" ", 1)[0] + ".") + " More in the conversation."
    return text


async def synthesize(text, voice=VOICE):
    import edge_tts
    speech = edge_tts.Communicate(spoken_text(text), voice, rate=os.getenv("ULTRON_RATE", "+3%"),
                                  pitch=os.getenv("ULTRON_PITCH", "+0Hz"))
    data = bytearray()
    async for part in speech.stream():
        if part["type"] == "audio":
            data.extend(part["data"])
    if not data:
        raise RuntimeError("empty voice response")
    return bytes(data)


def render(text, voice=VOICE):
    async def speak():
        return await asyncio.wait_for(synthesize(text, voice), timeout=15)
    return asyncio.run(speak())


if __name__ == "__main__":
    Path(sys.argv[2]).write_bytes(render(Path(sys.argv[1]).read_text(encoding="utf-8").strip()))
