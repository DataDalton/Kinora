"""
Movie repository with tag-aware queries and batch operations.
"""

from typing import List, Optional, Dict, Any
import asyncpg

from app.db.listing import containsPattern
from app.db.repositories.base import BaseRepository
from app.services.library_genres import addGenreConditions
from app.schemas.movie import Movie


class MovieRepository(BaseRepository[Movie]):
    """Repository for movie database operations."""

    tableName = "movies"
    modelClass = Movie

    @staticmethod
    def _listFilter(
        monitoredOnly: bool,
        status: Optional[str],
        search: Optional[str],
        genres: Optional[List[str]],
    ) -> tuple[str, List[Any]]:
        """The WHERE clause and parameters of the movie list, shared with the ids of everything it matches."""
        conditions: List[str] = []
        params: List[Any] = []
        if monitoredOnly:
            conditions.append("m.monitored = TRUE")
        if status:
            params.append(status)
            conditions.append(f"m.status = ${len(params)}")
        if search:
            params.append(containsPattern(search))
            conditions.append(f"m.title ILIKE ${len(params)}")
        addGenreConditions(conditions, params, "m.genres", genres)
        return (f"WHERE {' AND '.join(conditions)}" if conditions else ""), params

    async def listIds(
        self,
        monitoredOnly: bool = False,
        status: Optional[str] = None,
        search: Optional[str] = None,
        genres: Optional[List[str]] = None,
    ) -> List[int]:
        """Ids of every movie matching the list's filters, newest first."""
        whereClause, params = self._listFilter(monitoredOnly, status, search, genres)
        rows = await self.conn.fetch(f"SELECT m.id FROM movies m {whereClause} ORDER BY m.created_at DESC", *params)
        return [row["id"] for row in rows]

    async def listWithTags(
        self,
        limit: int = 100,
        offset: int = 0,
        monitoredOnly: bool = False,
        status: Optional[str] = None,
        search: Optional[str] = None,
        genres: Optional[List[str]] = None,
        groupCollections: bool = False,
    ) -> Dict[str, Any]:
        """
        Fetch movies with their tags in a single query using JSON aggregation. search matches
        the title without regard to case, and every genre in genres must be among the movie's.
        The total counts every movie matching the same filters, so pagination spans the filtered set.

        With groupCollections a page holds whole groups, a group being every matching movie of
        one collection or a single movie outside any. limit, offset and the total then count
        groups, so a collection is never split over two pages. movie_total always counts movies.
        """
        whereClause, filterParams = self._listFilter(monitoredOnly, status, search, genres)
        limitParam = len(filterParams) + 1

        query = f"""
            SELECT m.*,
                   COALESCE(
                   (SELECT json_agg(json_build_object('id', t.id, 'name', t.name, 'color', t.color))
                    FROM media_tags mt JOIN tags t ON t.id = mt.tag_id
                    WHERE mt.media_id = m.id AND mt.media_type = 'movie'),
                   '[]'::json
               ) as tags
            FROM movies m
            {whereClause}
            ORDER BY m.created_at DESC
            LIMIT ${limitParam} OFFSET ${limitParam + 1}
        """

        groupKey = "COALESCE('c' || m.collection_id, 'm' || m.id)"
        movieTotal = await self.conn.fetchval(f"SELECT COUNT(*) FROM movies m {whereClause}", *filterParams)
        total = movieTotal
        if groupCollections:
            # A group sorts by its newest movie, and its movies stay together in that order.
            query = f"""
                WITH matching AS (
                    SELECT m.*, {groupKey} AS group_key FROM movies m {whereClause}
                ),
                paged AS (
                    SELECT group_key, MAX(created_at) AS newest FROM matching
                    GROUP BY group_key ORDER BY newest DESC, group_key
                    LIMIT ${limitParam} OFFSET ${limitParam + 1}
                )
                SELECT m.*,
                       COALESCE(
                       (SELECT json_agg(json_build_object('id', t.id, 'name', t.name, 'color', t.color))
                        FROM media_tags mt JOIN tags t ON t.id = mt.tag_id
                        WHERE mt.media_id = m.id AND mt.media_type = 'movie'),
                       '[]'::json
                   ) as tags
                FROM matching m JOIN paged ON paged.group_key = m.group_key
                ORDER BY paged.newest DESC, m.group_key, m.created_at DESC
            """
            total = await self.conn.fetchval(
                f"SELECT COUNT(DISTINCT {groupKey}) FROM movies m {whereClause}", *filterParams
            )

        rows = await self.conn.fetch(query, *filterParams, limit, offset)
        movies = [dict(row) for row in rows]
        return {"movies": movies, "total": total, "movie_total": movieTotal}

    async def getWithTags(self, movieId: int) -> Optional[Dict[str, Any]]:
        """Fetch a single movie with its tags."""
        query = """
            SELECT m.*,
                   COALESCE(
                   (SELECT json_agg(json_build_object('id', t.id, 'name', t.name, 'color', t.color))
                    FROM media_tags mt JOIN tags t ON t.id = mt.tag_id
                    WHERE mt.media_id = m.id AND mt.media_type = 'movie'),
                   '[]'::json
               ) as tags
            FROM movies m
            WHERE m.id = $1
        """
        row = await self.conn.fetchrow(query, movieId)
        return dict(row) if row else None

    async def getByTmdbId(self, tmdbId: int) -> Optional[Movie]:
        """Find a movie by TMDB ID."""
        return await self.findOneBy("tmdb_id", tmdbId)

    async def getByImdbId(self, imdbId: str) -> Optional[Movie]:
        """Find a movie by IMDB ID."""
        return await self.findOneBy("imdb_id", imdbId)

    async def existsByTmdbId(self, tmdbId: int) -> bool:
        """Check if a movie with the given TMDB ID exists."""
        result = await self.conn.fetchval("SELECT EXISTS(SELECT 1 FROM movies WHERE tmdb_id = $1)", tmdbId)
        return result

    async def getWanted(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Get movies with status 'wanted' and monitored=true for wanted search."""
        rows = await self.conn.fetch(
            """
            SELECT m.*, mp.name as profile_name
            FROM movies m
            LEFT JOIN media_profiles mp ON m.media_profile_id = mp.id
            WHERE m.status = 'wanted' AND m.monitored = TRUE
            ORDER BY m.created_at DESC
            LIMIT $1
            """,
            limit,
        )
        return [dict(row) for row in rows]

    async def updateStatus(self, movieId: int, status: str) -> Optional[Movie]:
        """Update movie status."""
        return await self.update(movieId, {"status": status})

    async def updateStatusBatch(self, ids: List[int], status: str) -> int:
        """Batch update status for multiple movies."""
        return await self.updateBatch(ids, {"status": status})

    async def updateMonitoredBatch(self, ids: List[int], monitored: bool) -> int:
        """Batch update monitored flag for multiple movies."""
        return await self.updateBatch(ids, {"monitored": monitored})

    async def updateFileInfo(
        self,
        movieId: int,
        hasFile: bool,
        filePath: Optional[str] = None,
        fileSize: Optional[int] = None,
        qualityDetected: Optional[str] = None,
        codec: Optional[str] = None,
        resolution: Optional[str] = None,
    ) -> Optional[Movie]:
        """Update file-related fields for a movie."""
        data = {
            "has_file": hasFile,
            "file_path": filePath,
            "file_size": fileSize,
            "quality_detected": qualityDetected,
            "codec": codec,
            "resolution": resolution,
        }
        # Remove None values
        data = {k: v for k, v in data.items() if v is not None or k == "has_file"}
        return await self.update(movieId, data)

    async def refreshMetadata(self, movieId: int, metadata: Dict[str, Any]) -> Optional[Movie]:
        """Update movie with fresh metadata from TMDB."""
        return await self.update(movieId, metadata)

    async def searchFullText(self, query: str, limit: int = 20) -> List[Movie]:
        """Full-text search on movie titles."""
        rows = await self.conn.fetch(
            """
            SELECT * FROM movies
            WHERE to_tsvector('english', title) @@ plainto_tsquery('english', $1)
            ORDER BY ts_rank(to_tsvector('english', title), plainto_tsquery('english', $1)) DESC
            LIMIT $2
            """,
            query,
            limit,
        )
        return [self.modelClass(**dict(row)) for row in rows]

    async def deleteWithRelations(self, movieId: int) -> bool:
        """Delete a movie and all related records (tags, history, blocklist)."""
        # These could be done in a transaction, but CASCADE on FK handles some
        await self.conn.execute("DELETE FROM download_history WHERE media_type = 'movie' AND media_id = $1", movieId)
        await self.conn.execute("DELETE FROM blocklist WHERE media_type = 'movie' AND media_id = $1", movieId)
        await self.conn.execute("DELETE FROM media_tags WHERE media_type = 'movie' AND media_id = $1", movieId)
        return await self.delete(movieId)

    async def getStats(self) -> Dict[str, Any]:
        """Get movie statistics."""
        stats = await self.conn.fetchrow("""
            SELECT
                COUNT(*) as total,
                COUNT(*) FILTER (WHERE monitored = TRUE) as monitored,
                COUNT(*) FILTER (WHERE has_file = TRUE) as with_files,
                COUNT(*) FILTER (WHERE status = 'wanted') as wanted,
                COUNT(*) FILTER (WHERE status = 'downloading') as downloading,
                COALESCE(SUM(file_size), 0) as total_size
            FROM movies
            """)
        return dict(stats)
