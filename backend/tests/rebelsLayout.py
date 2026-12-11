"""
The file layout of the release "Star Wars Rebels (2014) Season 1 S01 + Extras (1080p BluRay x265 HEVC
10bit AC3 5.1 RCVR) REPACK", names only, which the extras tests build with tiny files.

Its Featurettes folder holds the special Spark of Rebellion in two parts, animated shorts that TMDB may
list as specials, and Rebels Recon, one "Inside" featurette per episode.
"""

import os
from typing import Dict, List

TORRENT = "Star Wars Rebels (2014) Season 1 S01 + Extras (1080p BluRay x265 HEVC 10bit AC3 5.1 RCVR) REPACK"
SHOW_TITLE = "Star Wars Rebels"

EPISODE_TITLES = [
    "Droids in Distress",
    "Fighter Flight",
    "Rise of the Old Masters",
    "Breaking Ranks",
    "Out of Darkness",
    "Empire Day",
    "Gathering Forces",
    "Path of the Jedi",
    "Idiot's Array",
    "Vision of Hope",
    "Call to Action",
    "Rebel Resolve",
    "Fire Across the Galaxy",
]

# Season 0 as TMDB lists it, the premiere first and then the animated shorts.
SPECIAL_TITLES = [
    "Spark of Rebellion",
    "The Machine in the Ghost",
    "Art Attack",
    "Entanglement",
    "Property of Ezra Bridger",
]

FEATURETTES = [
    "Featurettes/Spark of Rebellion - Part 1.mkv",
    "Featurettes/Spark of Rebellion - Part 2.mkv",
    "Featurettes/Rebels - The Ultimate Guide.mkv",
    "Featurettes/Season 2 A Look Ahead.mkv",
    "Featurettes/Rebels Infiltrates Star Wars Celebration 2015.mkv",
]
ANIMATED_SHORTS = [
    "Featurettes/Animated Shorts/Entanglement.mkv",
    "Featurettes/Animated Shorts/Property of Ezra Bridger.mkv",
    "Featurettes/Animated Shorts/The Machine in the Ghost.mkv",
]
# One Rebels Recon featurette for the premiere and one for each of the first twelve episodes.
RECON_SUBJECTS = ["Spark of Rebellion"] + EPISODE_TITLES[:12]
REBELS_RECON = [f"Featurettes/Rebels Recon/Inside {subject}.mkv" for subject in RECON_SUBJECTS]
EXTRAS = FEATURETTES + ANIMATED_SHORTS + REBELS_RECON


def episodeName(number: int) -> str:
    return f"Star Wars Rebels (2014) - S01E{number:02d} - {EPISODE_TITLES[number - 1]} (1080p BluRay x265 RCVR).mkv"


def episodeNames() -> List[str]:
    return [episodeName(number) for number in range(1, len(EPISODE_TITLES) + 1)]


def build(downloadRoot: str) -> Dict[str, str]:
    """Write the release under a download folder with a few bytes per file. Returns relative path to absolute path."""
    torrentFolder = os.path.join(downloadRoot, TORRENT)
    paths = {}
    for relative in episodeNames() + EXTRAS:
        path = os.path.join(torrentFolder, *relative.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(relative.encode("utf-8"))
        paths[relative] = path
    return paths
