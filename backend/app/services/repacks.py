"""
Repacks and propers of files already in the library.

A REPACK or PROPER is the same cut re-released by the group that made it, to fix a broken
first release. A profile set to download them replaces a file when one from the same group
at the same resolution appears. The release a file came from is the title of the item's
latest completed download.
"""

from typing import Any, Optional

from app.services import release_vocab

# What a profile does with repacks and propers. download prefers them when choosing and
# replaces a file with its fixed version. prefer only prefers them when choosing. ignore
# treats them like any other release.
REPACK_POLICIES = ("download", "prefer", "ignore")
DEFAULT_REPACK_POLICY = "download"


def policyOf(profile: Any) -> str:
    policy = getattr(profile, "repack_policy", None)
    return policy if policy in REPACK_POLICIES else DEFAULT_REPACK_POLICY


def prefersRepacks(profile: Any) -> bool:
    return policyOf(profile) != "ignore"


def replacesWithRepacks(profile: Any) -> bool:
    return policyOf(profile) == "download"


def isRepackOf(currentTitle: Optional[str], candidateTitle: Optional[str]) -> bool:
    """
    True when the candidate is a REPACK or PROPER of the current release, from the same
    group at the same resolution. The current release itself never counts.
    """
    current = (currentTitle or "").strip()
    candidate = (candidateTitle or "").strip()
    if not current or not candidate or current.lower() == candidate.lower():
        return False
    if not (release_vocab.isProper(candidate) or release_vocab.isRepack(candidate)):
        return False
    currentGroup = release_vocab.releaseGroup(current)
    candidateGroup = release_vocab.releaseGroup(candidate)
    if not currentGroup or not candidateGroup or currentGroup.lower() != candidateGroup.lower():
        return False
    currentQuality = release_vocab.parseVideoTitle(current)["quality"]
    return currentQuality == release_vocab.parseVideoTitle(candidate)["quality"]


async def currentReleaseTitle(conn, mediaType: str, mediaId: int, episodeId: Optional[int] = None) -> Optional[str]:
    """Title of the latest completed download of an item, or of one episode of a series."""
    return await conn.fetchval(
        """
        SELECT torrent_title FROM download_history
        WHERE media_type = $1 AND media_id = $2 AND status = 'completed'
          AND ($3::int IS NULL OR episode_id = $3 OR $3 = ANY(COALESCE(episode_ids, '{}'::int[])))
        ORDER BY completed_at DESC NULLS LAST, created_at DESC
        LIMIT 1
        """,
        mediaType,
        mediaId,
        episodeId,
    )


async def episodeFile(conn, mediaType: str, seriesId: int, season: Optional[int], episode: int):
    """The episode row a release names, with its id, whether it has a file and whether it is monitored, or None."""
    if mediaType == "show":
        return await conn.fetchrow(
            "SELECT id, has_file, monitored FROM episodes "
            "WHERE show_id = $1 AND season_number = $2 AND episode_number = $3",
            seriesId,
            season,
            episode,
        )
    return await conn.fetchrow(
        """
        SELECT id, has_file, monitored FROM anime_episodes
        WHERE anime_id = $1
          AND (($2::int IS NOT NULL AND COALESCE(season_number, 1) = $2 AND season_episode = $3)
               OR episode_number = $3)
        ORDER BY ($2::int IS NOT NULL AND COALESCE(season_number, 1) = $2 AND season_episode = $3) DESC
        LIMIT 1
        """,
        seriesId,
        season,
        episode,
    )
