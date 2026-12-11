"""
Generated sample media for the subtitle tests.

ffmpeg has no PGS encoder, so pgsDisplaySets writes a small .sup by hand. Each subtitle is one
display set (presentation, window, palette, object and end segments) that shows a filled
rectangle, followed by a display set that clears it. speechClip writes a clip whose audio
holds voiced bursts at known times, which ffsubsync detects as speech.
"""

import math
import random
import struct
import subprocess
import wave
from typing import List, Tuple

PGS_CLOCK = 90000
PCS, WDS, PDS, ODS, END = 0x16, 0x17, 0x14, 0x15, 0x80


def run(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True, capture_output=True, timeout=120)


def _segment(kind: int, pts: float, payload: bytes) -> bytes:
    ticks = int(pts * PGS_CLOCK)
    return b"PG" + struct.pack(">IIBH", ticks, 0, kind, len(payload)) + payload


def _rectangle(width: int, height: int) -> bytes:
    """Run length coded lines of palette entry 1."""
    line = bytes([0x00, 0xC0 | (width >> 8), width & 0xFF, 0x01, 0x00, 0x00])
    return line * height


def pgsDisplaySets(cues: List[Tuple[float, float]], videoWidth: int = 320, videoHeight: int = 240) -> bytes:
    width, height = 120, 20
    x, y = (videoWidth - width) // 2, videoHeight - height - 10
    data = bytearray()
    for number, (start, end) in enumerate(cues):
        composition = number * 2
        data += _segment(
            PCS,
            start,
            struct.pack(">HHBHBBBB", videoWidth, videoHeight, 0x10, composition, 0x80, 0, 0, 1)
            + struct.pack(">HBBHH", 0, 0, 0, x, y),
        )
        data += _segment(WDS, start, struct.pack(">BBHHHH", 1, 0, x, y, width, height))
        data += _segment(PDS, start, struct.pack(">BB", 0, 0) + bytes([1, 235, 128, 128, 255]))
        rle = _rectangle(width, height)
        length = len(rle) + 4
        data += _segment(
            ODS,
            start,
            struct.pack(">HBB", 0, 0, 0xC0) + length.to_bytes(3, "big") + struct.pack(">HH", width, height) + rle,
        )
        data += _segment(END, start, b"")
        data += _segment(
            PCS, end, struct.pack(">HHBHBBBB", videoWidth, videoHeight, 0x10, composition + 1, 0x00, 0, 0, 0)
        )
        data += _segment(WDS, end, struct.pack(">BBHHHH", 1, 0, x, y, width, height))
        data += _segment(END, end, b"")
    return bytes(data)


def srtTime(seconds: float) -> str:
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{int(hours):02d}:{int(minutes):02d}:{secs:06.3f}".replace(".", ",")


def srtText(cues: List[Tuple[float, float]], shift: float = 0.0) -> str:
    return "".join(
        f"{number}\n{srtTime(start + shift)} --> {srtTime(end + shift)}\nLine {number}\n\n"
        for number, (start, end) in enumerate(cues, 1)
    )


def speechCues(duration: float = 60.0, seed: int = 3) -> List[Tuple[float, float]]:
    chooser = random.Random(seed)
    cues, start = [], 1.0
    while start < duration - 5:
        length = chooser.uniform(1.0, 2.5)
        cues.append((start, start + length))
        start += length + chooser.uniform(0.8, 3.0)
    return cues


def speechClip(path: str, wavPath: str, cues: List[Tuple[float, float]], duration: float = 60.0) -> None:
    """A small video whose audio holds voiced bursts, a pitch with harmonics at a syllable rate, during the cues."""
    rate = 16000
    chooser = random.Random(7)
    frames = [0] * int(rate * duration)
    for start, end in cues:
        for n in range(int(start * rate), int(end * rate)):
            t = n / rate
            envelope = 0.5 + 0.5 * math.sin(2 * math.pi * 4 * t)
            voiced = sum(weight * math.sin(2 * math.pi * pitch * t) for pitch, weight in _HARMONICS)
            value = envelope * (voiced + 0.3 * (chooser.random() - 0.5)) * 0.3
            frames[n] = int(max(-1.0, min(1.0, value)) * 32000)
    with wave.open(wavPath, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(struct.pack(f"<{len(frames)}h", *frames))
    # AAC audio, the codec most releases carry. test_aac_speech_clip runs this command under a timeout.
    run(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=160x120:rate=10",
        "-i",
        wavPath,
        "-t",
        str(duration),
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-c:a",
        "aac",
        path,
    )


_HARMONICS = ((150, 1.0), (300, 0.6), (450, 0.4), (600, 0.3), (900, 0.2))
