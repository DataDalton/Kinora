"""
Generated episodes for the media analysis tests.

Audio parts are tunes from ffmpeg's aevalsrc. A tune plays a new note from a two octave scale
every third of a second over a second voice, and its seed picks the notes, so two seeds sound
unrelated while one seed always gives the same samples. Video parts are lavfi test patterns,
black frames with a small moving box for credits, and each part is cut from its own source,
so a shared part is the same audio and picture in every episode while its position, and with
it the encoder's frame alignment, differs.

An episode is a list of parts and the truth table records where each named part starts and ends.
"""

import os
import subprocess
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

SAMPLE_RATE = 44100
VIDEO_SIZE = "320x180"
VIDEO_RATE = 24


@dataclass
class Part:
    name: str
    seconds: float
    seed: int
    # pattern, black or credits. credits is black with a moving white box.
    picture: str = "pattern"
    silent: bool = False
    # Seconds into the seed's tune the part starts at, so a part can replay a stretch of another.
    offset: float = 0.0


@dataclass
class Episode:
    path: str
    parts: List[Part]
    truth: Dict[str, Tuple[float, float]] = field(default_factory=dict)

    @property
    def duration(self) -> float:
        return sum(part.seconds for part in self.parts)


def _noteHash(step: str, seed: int, notes: int) -> str:
    """A note number from 0 to notes - 1 that looks random over steps and seeds."""
    value = f"sin({step}*12.9898+{seed}*78.233)*43758.5453"
    return f"floor({notes}*({value}-floor({value})))"


def tuneExpression(seed: int, offset: float = 0.0) -> str:
    """aevalsrc expression of the tune a seed names, starting offset seconds into it."""
    t = f"(t+{offset:.6f})"
    lead = f"220*pow(2,{_noteHash(f'floor({t}*3)', seed, 24)}/12)"
    under = f"110*pow(2,{_noteHash(f'floor({t}*1.7)', seed + 7, 12)}/12)"
    return f"0.35*sin(2*PI*{t}*{lead})+0.25*sin(2*PI*{t}*{under})+0.1*sin(4*PI*{t}*{under})"


def _pictureSource(part: Part, index: int) -> str:
    seconds = f"{part.seconds:.3f}"
    if part.picture == "black":
        return f"color=c=black:s={VIDEO_SIZE}:r={VIDEO_RATE}:d={seconds}"
    if part.picture == "credits":
        return (
            f"color=c=black:s={VIDEO_SIZE}:r={VIDEO_RATE}:d={seconds},"
            f"drawbox=x='mod(t*40,280)':y='mod(t*25,150)':w=40:h=12:color=white:t=fill"
        )
    # Patterns of different parts differ by their hue.
    return f"testsrc2=s={VIDEO_SIZE}:r={VIDEO_RATE}:d={seconds},hue=h={(part.seed * 47) % 360}"


def _soundSource(part: Part) -> str:
    seconds = f"{part.seconds:.3f}"
    if part.silent:
        return f"anullsrc=r={SAMPLE_RATE}:cl=stereo,atrim=duration={seconds}"
    return f"aevalsrc=exprs='{tuneExpression(part.seed, part.offset)}':s={SAMPLE_RATE}:d={seconds},aformat=channel_layouts=stereo"


def buildEpisode(
    path: str,
    parts: List[Part],
    chapters: Optional[List[Tuple[float, float, str]]] = None,
    audioCodec: str = "aac",
) -> Episode:
    """Write one episode made of parts, with optional chapters as (start, end, title)."""
    graph = []
    for index, part in enumerate(parts):
        graph.append(f"{_pictureSource(part, index)},format=yuv420p,setsar=1[v{index}]")
        graph.append(f"{_soundSource(part)}[a{index}]")
    joined = "".join(f"[v{index}][a{index}]" for index in range(len(parts)))
    graph.append(f"{joined}concat=n={len(parts)}:v=1:a=1[v][a]")
    args = ["ffmpeg", "-v", "error", "-y", "-filter_complex", ";".join(graph)]
    metadataPath = None
    if chapters:
        metadataPath = path + ".chapters.txt"
        with open(metadataPath, "w", encoding="utf-8") as metadata:
            metadata.write(";FFMETADATA1\n")
            for start, end, title in chapters:
                metadata.write(
                    f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={int(start * 1000)}\nEND={int(end * 1000)}\ntitle={title}\n"
                )
        args += ["-i", metadataPath, "-map_metadata", "0", "-map_chapters", "0"]
    args += [
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-g",
        "48",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        audioCodec,
        "-b:a",
        "128k",
        path,
    ]
    subprocess.run(args, check=True, capture_output=True)
    if metadataPath:
        os.remove(metadataPath)
    episode = Episode(path, parts)
    position = 0.0
    for part in parts:
        episode.truth[part.name] = (position, position + part.seconds)
        position += part.seconds
    return episode
