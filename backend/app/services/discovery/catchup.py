"""
The catch-up planner: finish a show before its next season starts.

The premiere comes from the calendar data, the air date of the first upcoming episode that
opens a season, else the next upcoming episode. A plan keeps a target date, by default the day
of that premiere. Episodes left are the aired regular episodes after the last one the profile
watched that it has not watched, in play order. episodesAired counts every aired regular
episode, so the share of the run watched is episodesAired less episodesLeft over episodesAired.
The episodes due each day spread the episodes left evenly over the days before the target, and
those watched today count toward today's share.

The Catch Up row of the home holds the next episode of each plan with episodes due today,
badged with how many are due.
"""

import math
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from app.services import watch_progress
from app.services.watch import cards as watchCards
from app.services.watch.cards import Viewer

SERIES = {
    "show": ("shows", "episodes", "show_id", "episode"),
    "anime": ("anime", "anime_episodes", "anime_id", "anime_episode"),
}
# Plans one profile keeps at most.
MAX_PLANS = 50
# Days ahead a target date may lie at most.
MAX_TARGET_DAYS = 3 * 366


class CatchupError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


async def _episodes(conn, seriesType: str, seriesId: int) -> List[Dict[str, Any]]:
    _table, episodes, parent, _episodeType = SERIES[seriesType]
    if seriesType == "show":
        sql = (
            "SELECT id, season_number AS season, episode_number AS number, title, has_file, air_date, "
            "FALSE AS absolute_numbering, episode_number AS absolute_number FROM episodes WHERE show_id = $1"
        )
    else:
        sql = (
            "SELECT e.id, COALESCE(e.season_number, 1) AS season, COALESCE(e.season_episode, e.episode_number) AS number, "
            "e.title, e.has_file, e.air_date, COALESCE(a.absolute_numbering, FALSE) AS absolute_numbering, "
            "e.episode_number AS absolute_number FROM anime_episodes e JOIN anime a ON a.id = e.anime_id "
            "WHERE e.anime_id = $1"
        )
    rows = await conn.fetch(sql, seriesId)
    return sorted((dict(row) for row in rows), key=watch_progress._episodeOrder)


def premiereOf(episodes: List[Dict[str, Any]], today: date) -> Optional[Dict[str, Any]]:
    """The next season premiere after today, else the next episode, as {date, season, number}."""
    upcoming = sorted(
        (
            episode
            for episode in episodes
            if episode["air_date"] and episode["air_date"] > today and (episode["season"] or 0) != 0
        ),
        key=lambda episode: (episode["air_date"], episode["season"] or 0, episode["number"] or 0),
    )
    if not upcoming:
        return None
    opener = next((episode for episode in upcoming if (episode["number"] or 0) == 1), upcoming[0])
    return {"date": opener["air_date"], "season": opener["season"], "number": opener["number"]}


def remainingEpisodes(
    episodes: List[Dict[str, Any]], progress: Dict[int, Dict[str, Any]], today: date
) -> List[Dict[str, Any]]:
    """Aired regular episodes after the last watched one that the profile has not watched, in play order."""
    regular = [episode for episode in episodes if (episode["season"] or 0) != 0]
    watched = [index for index, episode in enumerate(regular) if progress.get(episode["id"], {}).get("watched")]
    start = (max(watched) + 1) if watched else 0
    return [
        episode
        for episode in regular[start:]
        if (episode["air_date"] is None or episode["air_date"] <= today)
        and not progress.get(episode["id"], {}).get("watched")
    ]


def airedCount(episodes: List[Dict[str, Any]], today: date) -> int:
    """Regular episodes that aired by today, the length of the run a plan works through."""
    return sum(
        1
        for episode in episodes
        if (episode["season"] or 0) != 0 and (episode["air_date"] is None or episode["air_date"] <= today)
    )


def dueToday(remaining: int, watchedToday: int, daysLeft: int) -> int:
    """Episodes still due today when remaining are left now and watchedToday were watched today."""
    if remaining <= 0:
        return 0
    perDay = math.ceil((remaining + watchedToday) / max(1, daysLeft))
    return max(0, perDay - watchedToday)


async def planState(
    conn, viewer: Viewer, seriesType: str, seriesId: int, targetDate: Optional[date] = None
) -> Optional[Dict[str, Any]]:
    """
    Where a series stands for a plan: the premiere, the target, episodes left and due today and
    the next ones to play. None when the series is gone or the profile's content filter hides it.
    """
    table, _episodes_table, _parent, episodeType = SERIES[seriesType]
    filterSql, filterParams = await viewer.contentFilter(conn, seriesType, "s", 2)
    series = await conn.fetchrow(
        f"SELECT s.id, s.title, s.poster_path, s.backdrop_path FROM {table} s WHERE s.id = $1 AND {filterSql}",
        seriesId,
        *filterParams,
    )
    if series is None:
        return None
    episodes = await _episodes(conn, seriesType, seriesId)
    today = viewer.today
    merged = await watch_progress._progressRows(
        conn, viewer.profileId, [(episodeType, episode["id"]) for episode in episodes]
    )
    progress = {mediaId: value for (_mediaType, mediaId), value in merged.items()}
    remaining = remainingEpisodes(episodes, progress, today)
    watchedToday = sum(
        1
        for value in progress.values()
        if value.get("watched") and value.get("lastWatchedAt") and value["lastWatchedAt"].date() == today
    )
    premiere = premiereOf(episodes, today)
    target = targetDate or (premiere["date"] if premiere else None)
    daysLeft = (target - today).days if target else None
    due = dueToday(len(remaining), watchedToday, daysLeft) if daysLeft and daysLeft > 0 else 0
    playable = [episode for episode in remaining if episode["has_file"]]
    return {
        "seriesType": seriesType,
        "seriesId": seriesId,
        "title": series["title"] or "",
        "posterPath": series["poster_path"],
        "backdropPath": series["backdrop_path"],
        "premiere": (
            {"date": premiere["date"].isoformat(), "season": premiere["season"], "episode": premiere["number"]}
            if premiere
            else None
        ),
        "targetDate": target.isoformat() if target else None,
        "daysLeft": daysLeft,
        "episodesLeft": len(remaining),
        "episodesAired": airedCount(episodes, today),
        "missingFiles": len(remaining) - len(playable),
        "perDay": math.ceil(len(remaining) / daysLeft) if daysLeft and daysLeft > 0 and remaining else 0,
        "dueToday": due,
        "watchedToday": watchedToday,
        "nextEpisodes": [
            {
                "mediaType": episodeType,
                "id": episode["id"],
                "code": watch_progress.episodeCode(episode),
                "title": episode["title"],
            }
            for episode in playable[: max(due, 1)]
        ],
        "done": not remaining,
    }


async def _plans(conn, profileId: int) -> List[Dict[str, Any]]:
    rows = await conn.fetch(
        "SELECT series_type, series_id, target_date, created_at FROM catchup_plans WHERE profile_id = $1 "
        "ORDER BY target_date, created_at",
        profileId,
    )
    return [dict(row) for row in rows]


async def listPlans(conn, viewer: Viewer) -> List[Dict[str, Any]]:
    states = []
    for plan in await _plans(conn, viewer.profileId):
        if not viewer.canView(plan["series_type"]):
            continue
        state = await planState(conn, viewer, plan["series_type"], plan["series_id"], plan["target_date"])
        if state is not None:
            states.append({**state, "planned": True})
    return states


async def seriesPlan(conn, viewer: Viewer, seriesType: str, seriesId: int) -> Optional[Dict[str, Any]]:
    """The plan of a series, or the suggestion for one when none is kept."""
    target = await conn.fetchval(
        "SELECT target_date FROM catchup_plans WHERE profile_id = $1 AND series_type = $2 AND series_id = $3",
        viewer.profileId,
        seriesType,
        seriesId,
    )
    state = await planState(conn, viewer, seriesType, seriesId, target)
    if state is None:
        return None
    return {**state, "planned": target is not None}


async def savePlan(conn, viewer: Viewer, seriesType: str, seriesId: int, targetDate: Optional[date]) -> Dict[str, Any]:
    if seriesType not in SERIES:
        raise CatchupError("seriesType is show or anime.")
    if not viewer.canView(seriesType):
        raise CatchupError("This library is not open to you.", 403)
    state = await planState(conn, viewer, seriesType, seriesId)
    if state is None:
        raise CatchupError("Series not found", 404)
    target = targetDate or (date.fromisoformat(state["premiere"]["date"]) if state["premiere"] else None)
    if target is None:
        raise CatchupError("No new episodes are on the calendar yet. Pick a date to finish by.")
    if target <= viewer.today:
        raise CatchupError("Pick a date after today.")
    if target > viewer.today + timedelta(days=MAX_TARGET_DAYS):
        raise CatchupError("Pick a date within three years.")
    count = await conn.fetchval("SELECT count(*) FROM catchup_plans WHERE profile_id = $1", viewer.profileId)
    exists = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM catchup_plans WHERE profile_id = $1 AND series_type = $2 AND series_id = $3)",
        viewer.profileId,
        seriesType,
        seriesId,
    )
    if not exists and count >= MAX_PLANS:
        raise CatchupError(f"A profile keeps at most {MAX_PLANS} plans. Remove a finished one first.", 409)
    await conn.execute(
        """
        INSERT INTO catchup_plans (profile_id, series_type, series_id, target_date) VALUES ($1, $2, $3, $4)
        ON CONFLICT (profile_id, series_type, series_id) DO UPDATE SET target_date = EXCLUDED.target_date
        """,
        viewer.profileId,
        seriesType,
        seriesId,
        target,
    )
    return await seriesPlan(conn, viewer, seriesType, seriesId)


async def removePlan(conn, viewer: Viewer, seriesType: str, seriesId: int) -> bool:
    result = await conn.execute(
        "DELETE FROM catchup_plans WHERE profile_id = $1 AND series_type = $2 AND series_id = $3",
        viewer.profileId,
        seriesType,
        seriesId,
    )
    return not result.endswith(" 0")


def dueBadge(due: int) -> str:
    return "1 episode today" if due == 1 else f"{due} episodes today"


async def rowCards(conn, viewer: Viewer, offset: int, limit: int) -> Tuple[List[Dict[str, Any]], bool]:
    """The next episode of each plan with episodes due today, soonest target first."""
    picked: List[Tuple[Tuple[str, int], int]] = []
    for plan in await _plans(conn, viewer.profileId):
        if plan["target_date"] <= viewer.today or not viewer.canView(plan["series_type"]):
            continue
        state = await planState(conn, viewer, plan["series_type"], plan["series_id"], plan["target_date"])
        if state is None or state["dueToday"] <= 0 or not state["nextEpisodes"]:
            continue
        first = state["nextEpisodes"][0]
        picked.append(((first["mediaType"], first["id"]), state["dueToday"]))
    cards = await watchCards.playableCards(conn, viewer, [ref for ref, _due in picked])
    ordered = [
        {**cards[ref], "badge": dueBadge(due)} for ref, due in picked if ref in cards and cards[ref]["playable"]
    ]
    return ordered[offset : offset + limit], len(ordered) > offset + limit
