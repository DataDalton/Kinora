"""
The music library by its real folders.

The tops are the music root folders. A folder lists the folders below it that hold tracks,
with how many tracks each holds at any depth, and the tracks directly in it. Everything is
read from the track paths in the database, so a folder never touches the disk and only
folders inside a music root folder can be opened.
"""

import posixpath
from typing import Any, Dict, List, Optional

from app.services import music_listening, profiles


class FolderError(ValueError):
    pass


def _likePrefix(prefix: str) -> str:
    """A LIKE pattern matching every path under prefix, with LIKE's wildcards escaped."""
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


async def roots(conn) -> List[Dict[str, Any]]:
    rows = await conn.fetch("""
        SELECT rf.id, rf.name, rtrim(rf.root_path, '/') AS path,
               (SELECT count(*) FROM tracks t WHERE t.has_file
                AND t.file_path LIKE replace(replace(replace(rtrim(rf.root_path, '/'), '\\', '\\\\'), '%', '\\%'),
                                             '_', '\\_') || '/%') AS tracks
        FROM root_folders rf WHERE rf.media_type = 'music' AND rf.root_path IS NOT NULL
        ORDER BY rf.name, rf.id
        """)
    return [{"id": row["id"], "name": row["name"], "path": row["path"], "trackCount": row["tracks"]} for row in rows]


def normalizeFolder(path: str) -> str:
    """An absolute folder path without dot segments or a trailing slash. Server paths are always absolute."""
    cleaned = posixpath.normpath("/" + path.strip().replace("\\", "/").lstrip("/"))
    return cleaned.rstrip("/") or "/"


async def folder(conn, profile: Dict[str, Any], path: str) -> Dict[str, Any]:
    """The subfolders and tracks of one folder inside a music root folder."""
    folderPath = normalizeFolder(path)
    rootList = await roots(conn)
    root = next(
        (entry for entry in rootList if folderPath == entry["path"] or folderPath.startswith(entry["path"] + "/")),
        None,
    )
    if root is None:
        raise FolderError("That folder is not inside a music root folder.")
    prefix = folderPath + "/"
    # Subfolders and their counts hold only the tracks the profile may see, so a kids profile
    # gets no folder that holds nothing but explicit tracks.
    contentFilter, filterParams = await profiles.profileContentFilter(conn, profile, "track", "t", paramStart=3)
    rows = await conn.fetch(
        f"""
        SELECT split_part(substr(t.file_path, $2), '/', 1) AS name, count(*) AS tracks
        FROM tracks t
        WHERE t.has_file AND t.file_path LIKE $1 AND strpos(substr(t.file_path, $2), '/') > 0 AND {contentFilter}
        GROUP BY 1 ORDER BY lower(split_part(substr(t.file_path, $2), '/', 1))
        """,
        _likePrefix(prefix),
        len(prefix) + 1,
        *filterParams,
    )
    folders = [
        {"name": row["name"], "path": prefix + row["name"], "trackCount": row["tracks"]} for row in rows if row["name"]
    ]
    tracks = await music_listening.trackCards(
        conn,
        profile,
        "t.has_file AND t.file_path LIKE $1 AND strpos(substr(t.file_path, $2), '/') = 0",
        [_likePrefix(prefix), len(prefix) + 1],
        orderBy="t.disk_number NULLS FIRST, t.track_position NULLS FIRST, lower(t.file_path), t.id",
    )
    parent: Optional[str] = posixpath.dirname(folderPath) if folderPath != root["path"] else None
    return {
        "path": folderPath,
        "name": posixpath.basename(folderPath) or folderPath,
        "root": root,
        "parent": parent,
        "folders": folders,
        "tracks": tracks,
    }
