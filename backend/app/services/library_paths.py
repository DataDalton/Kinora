"""
Checks that keep file operations inside the configured root folders, and that a root folder
chosen for a new item belongs to that item's library.

Paths are compared after os.path.realpath, so symlinks and ".." segments resolve before the
check. A path must sit below a root folder's library path or download path. The root folder
itself is never accepted, so a delete cannot remove a whole library.
"""

import os
from typing import List, Optional

import asyncpg
from fastapi import HTTPException, status

from app.services import media_types


def resolvePath(path: str) -> str:
    """The absolute path with symlinks and relative segments resolved."""
    return os.path.realpath(os.path.abspath(path))


async def configuredRoots(conn: asyncpg.Connection) -> List[str]:
    """The resolved library path and download path of every root folder."""
    rows = await conn.fetch("SELECT root_path, download_path FROM root_folders")
    roots = set()
    for row in rows:
        for column in ("root_path", "download_path"):
            if row[column]:
                roots.add(resolvePath(row[column]))
    return sorted(roots)


async def downloadRoots(conn: asyncpg.Connection) -> List[str]:
    """The resolved download path of every root folder, where downloads may still be seeding."""
    rows = await conn.fetch("SELECT download_path FROM root_folders WHERE download_path IS NOT NULL")
    return sorted({resolvePath(row["download_path"]) for row in rows if row["download_path"]})


def isInsideRoots(path: str, roots: List[str]) -> bool:
    """True when the resolved path sits below one of the roots. A root itself does not count."""
    resolved = resolvePath(path)
    for root in roots:
        try:
            common = os.path.commonpath([resolved, root])
        except ValueError:
            # Paths on different drives share no common path.
            continue
        if common == root and resolved != root:
            return True
    return False


async def requireLibraryPath(conn: asyncpg.Connection, path: Optional[str]) -> str:
    """
    The resolved path when it sits inside a configured root folder. Any other path is
    refused with a 400 so no file operation reaches the rest of the server.
    """
    if not path:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A file path is required")
    if not isInsideRoots(path, await configuredRoots(conn)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The path must be inside a configured root folder",
        )
    return resolvePath(path)


async def requireRootFolderFor(conn: asyncpg.Connection, rootFolderId: Optional[int], mediaType: str) -> Optional[int]:
    """
    The root folder id when it names a root folder of the media type's library, or None when
    no folder was chosen. A missing folder or one of another library is refused with a 400.
    """
    if rootFolderId is None:
        return None
    folderType = await conn.fetchval("SELECT media_type FROM root_folders WHERE id = $1", rootFolderId)
    if folderType is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Root folder not found")
    if folderType != media_types.scopeOf(mediaType):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"The root folder belongs to the {media_types.SCOPE_LABELS.get(folderType, folderType)} library",
        )
    return rootFolderId
