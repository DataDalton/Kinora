"""What a monitoring choice would start downloading, counted before the choice is saved."""

from datetime import date
from typing import Optional

from app.services.anime_sync import UNDATED_AIRED_SQL
from app.services.show_sync import SPECIALS_SEASON, existingRowsRule

# Per series type, its rows as e with the series as s, the column holding the series' id, and the
# SQL of a row's date. A movie series has no flag of its own that a search reads, so each of its
# movies is searched by the movie's flag alone. An anime episode that aired without a known date
# counts as an old one, as anime_sync.applyEpisodeMonitoring reads it.
_SOURCES = {
    "movieSeries": ("movies e", "e.collection_id", "e.release_date::date", "e.monitored", ""),
    "show": (
        "episodes e JOIN shows s ON s.id = e.show_id",
        "e.show_id",
        "e.air_date",
        "(s.monitored AND e.monitored)",
        f"AND e.season_number <> {SPECIALS_SEASON}",
    ),
    "anime": (
        "anime_episodes e JOIN anime s ON s.id = e.anime_id",
        "e.anime_id",
        f"(CASE WHEN {UNDATED_AIRED_SQL} THEN DATE '0001-01-01' ELSE e.air_date END)",
        "(s.monitored AND e.monitored)",
        "",
    ),
}


async def missingCount(conn, kind: str, seriesId: int, choice: Optional[str], today: Optional[date] = None) -> int:
    """
    How many released movies or episodes without a file the choice would start downloading, the
    ones already monitored left out. kind is movieSeries, show or anime.
    """
    table, seriesColumn, dateSql, searched, withoutSpecials = _SOURCES[kind]
    every, wanted = existingRowsRule(True, choice, dateSql)
    if every is False:
        return 0
    # Everything monitors the specials a show already has, and the dated choices leave them out.
    narrowed = "" if every else f"AND {wanted} {withoutSpecials}"
    return await conn.fetchval(
        f"""
        SELECT count(*) FROM {table}
        WHERE {seriesColumn} = $1 AND NOT COALESCE(e.has_file, FALSE) AND NOT COALESCE({searched}, FALSE)
          AND {dateSql} <= $2 {narrowed}
        """,
        seriesId,
        today or date.today(),
    )
