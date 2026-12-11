"""
The library health report of one show, for the "Needs attention" line of its Manage page.

The report only reads the database and the show's folder. It lists video files in the folder
that no episode holds, and episodes whose file was found by its title or as a part rather than
by its numbers. Episodes without a file are left out, since the season rows already count them.
It never renames, moves or deletes anything.
"""

import asyncio
import os
from typing import Any, Dict, List, Optional

from app.services import episode_matching, extras_detection, file_types
from app.services.folder_selector import resolve_media_folder


def _videoFiles(folder: str) -> List[str]:
    """Every video file under folder outside extras folders, in path order."""
    found = []
    for root, _dirs, files in os.walk(folder):
        for name in files:
            path = os.path.join(root, name)
            if file_types.isVideo(name) and not extras_detection.isExtraUnder(path, folder):
                found.append(path)
    return sorted(found)


def _episodeEntry(row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "seasonNumber": row["season_number"],
        "episodeNumber": row["episode_number"],
        "title": row["title"],
    }


def unmatchedFiles(paths: List[str], rows: List[Dict[str, Any]]) -> List[str]:
    """
    The paths no episode holds. A later part beside a recorded part belongs to that episode,
    and another file named for an episode that has a file is one of its versions.
    """
    recorded = {row["file_path"] for row in rows if row["file_path"]}
    recordedBases = {episode_matching.partBase(path) for path in recorded}
    withFile = {(row["season_number"], row["episode_number"]) for row in rows if row["file_path"]}
    unmatched = []
    for path in paths:
        if path in recorded or episode_matching.partBase(path) in recordedBases:
            continue
        ref = episode_matching.parseFile(path)
        if ref is not None and all(
            ((ref.season if ref.season is not None else 1), number) in withFile for number in ref.episodes
        ):
            continue
        unmatched.append(path)
    return unmatched


async def showHealth(conn, showId: int) -> Optional[Dict[str, Any]]:
    """The health report of a show, or None when the show does not exist."""
    show = await conn.fetchrow("SELECT id, root_folder_id FROM shows WHERE id = $1", showId)
    if show is None:
        return None
    rows = [
        dict(row)
        for row in await conn.fetch(
            "SELECT id, season_number, episode_number, title, file_path, file_match "
            "FROM episodes WHERE show_id = $1 ORDER BY season_number, episode_number",
            showId,
        )
    ]
    # The show's folder is found from any of its episode files.
    anyFile = next((row["file_path"] for row in rows if row["file_path"]), None)
    folder = await resolve_media_folder(conn, show["root_folder_id"], anyFile)
    paths = await asyncio.to_thread(_videoFiles, folder) if folder and os.path.isdir(folder) else []

    return {
        "folder": folder,
        "unmatchedFiles": [os.path.relpath(path, folder) if folder else path for path in unmatchedFiles(paths, rows)],
        "matchedByTitleOrPart": [
            {**_episodeEntry(row), "how": row["file_match"]} for row in rows if row["file_match"] and row["file_path"]
        ],
    }
