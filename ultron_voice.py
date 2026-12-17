"""Ultron voice for Hermes: deep neural voice + metallic machine effect.

Called by Hermes's command TTS provider:
    python ultron_voice.py <input_text_file> <output_audio_file>
An original synthetic voice (not a clone of any actor).
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import edge_tts

VOICE = os.environ.get("ULTRON_VOICE", "en-US-ChristopherNeural")
PITCH = os.environ.get("ULTRON_PITCH", "-14Hz")
RATE = os.environ.get("ULTRON_RATE", "-6%")

# Low layer an octave-ish below for weight, a short comb echo for the metal ring,
# a slow flanger for the "machine" shimmer, then loudness normalise.
FILTER = (
    "[0:a]asplit=2[a][b];"
    "[b]asetrate=24000*0.82,aresample=24000,atempo=1.2195,volume=0.45[low];"
    "[a][low]amix=inputs=2:normalize=0[m];"
    "[m]aecho=0.8:0.6:9|17:0.35|0.22,flanger=delay=2:depth=2:speed=0.25,"
    "equalizer=f=120:t=q:w=1:g=4,equalizer=f=3200:t=q:w=1.2:g=3,"
    "loudnorm=I=-16:TP=-1.5[out]"
)


def main() -> None:
    text = Path(sys.argv[1]).read_text(encoding="utf-8").strip() or "..."
    out = Path(sys.argv[2])
    ffmpeg = shutil.which("ffmpeg")
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "raw.mp3"
        asyncio.run(
            edge_tts.Communicate(text, VOICE, pitch=PITCH, rate=RATE).save(str(raw))
        )
        if not ffmpeg:
            shutil.copyfile(raw, out)
            return
        codec = ["-c:a", "libmp3lame", "-b:a", "128k"] if out.suffix == ".mp3" else []
        subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error", "-i", str(raw), "-filter_complex",
             FILTER, "-map", "[out]", "-ar", "24000", *codec, str(out)],
            check=True,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )


if __name__ == "__main__":
    main()
