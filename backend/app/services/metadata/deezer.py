from typing import List, Dict, Any, Optional
from datetime import datetime

from app.core.cache import cacheGet, cacheSet, CACHE_TTL_LONG
from app.core.http_client import http_get
from app.services import metadata_cache
from app.services.indexers.custom import pacing

# Detail records (artist/album/track) are effectively immutable, so their
# persistent rows stay valid for a week. Searches and charts keep the normal TTL.
DETAIL_PERSIST_TTL = 7 * 86400

# Endpoint prefixes whose payloads change over time and keep the short TTL.
_VOLATILE_PREFIXES = ("search/", "chart", "genre", "radio")

# Deezer limits how many requests one address sends in a short window. Every request takes a
# slot in one schedule shared through the cache by the API and every worker, spaced so the
# window's quota is never exceeded.
PACE_KEY = "metadata:deezer:pace"
QUOTA_REQUESTS = 50
QUOTA_WINDOW_SECONDS = 5.0
REQUEST_SPACING_SECONDS = QUOTA_WINDOW_SECONDS / QUOTA_REQUESTS
# Deezer answers an exceeded quota with HTTP 200 and an error of this code. The request is
# retried after a pause that doubles on each attempt, and the pause holds every other request too.
QUOTA_ERROR_CODE = 4
QUOTA_RETRIES = 3
QUOTA_BACKOFF_SECONDS = QUOTA_WINDOW_SECONDS
# Tracks asked for per page of an album's track list, enough for a whole album in one page.
ALBUM_TRACK_PAGE_SIZE = 1000


def isQuotaError(data: Any) -> bool:
    """Whether a Deezer answer reports an exceeded request quota."""
    error = data.get("error") if isinstance(data, dict) else None
    return isinstance(error, dict) and error.get("code") == QUOTA_ERROR_CODE


class DeezerService:
    """
    Deezer API service for fetching music metadata and discovery
    Public API with no authentication required for most endpoints
    """

    BASE_URL = "https://api.deezer.com"

    async def _request(self, endpoint: str, params: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        Make a request to Deezer API with two-tier caching: Dragonfly first, then
        the persistent metadata_cache table, then the network. A stale persistent
        row is served if Deezer is unreachable.
        """
        if params is None:
            params = {}

        cache_key = f"deezer:{endpoint}:{str(dict(sorted(params.items())))}"
        cached = await cacheGet(cache_key)
        if cached:
            return cached

        persisted = await metadata_cache.getFresh(cache_key)
        if persisted is not None:
            await cacheSet(cache_key, persisted, expire=CACHE_TTL_LONG)
            return persisted

        for attempt in range(QUOTA_RETRIES + 1):
            await pacing.waitForKeySlot(PACE_KEY, "Deezer", REQUEST_SPACING_SECONDS)
            try:
                response = await http_get(f"{self.BASE_URL}/{endpoint}", params=params)
                response.raise_for_status()
                data = response.json()
            except Exception:
                stale = await metadata_cache.getStale(cache_key)
                if stale is not None:
                    return stale
                raise
            if not isQuotaError(data) or attempt == QUOTA_RETRIES:
                break
            await pacing.pushBackKey(PACE_KEY, QUOTA_BACKOFF_SECONDS * 2**attempt)

        if "error" in data:
            raise ValueError(f"Deezer API error: {data['error'].get('message', 'Unknown error')}")

        is_volatile = endpoint.startswith(_VOLATILE_PREFIXES)
        persist_ttl = CACHE_TTL_LONG if is_volatile else DETAIL_PERSIST_TTL

        await cacheSet(cache_key, data, expire=CACHE_TTL_LONG)
        await metadata_cache.setCached(cache_key, "deezer", data, persist_ttl)
        return data

    async def search_artist(self, query: str, limit: int = 25) -> List[Dict[str, Any]]:
        """
        Search for artists by name
        """
        params = {"q": query, "limit": limit}
        data = await self._request("search/artist", params)
        return data.get("data", [])

    async def get_artist(self, artist_id: int) -> Dict[str, Any]:
        """
        Get detailed artist information
        """
        return await self._request(f"artist/{artist_id}")

    async def get_artist_top_tracks(self, artist_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        """
        Get artist's top tracks
        """
        params = {"limit": limit}
        data = await self._request(f"artist/{artist_id}/top", params)
        return data.get("data", [])

    async def get_artist_albums(self, artist_id: int, limit: int = 100) -> List[Dict[str, Any]]:
        """
        Get all albums from an artist
        """
        params = {"limit": limit}
        data = await self._request(f"artist/{artist_id}/albums", params)
        return data.get("data", [])

    async def search_album(self, query: str, limit: int = 25) -> List[Dict[str, Any]]:
        """
        Search for albums by title
        """
        params = {"q": query, "limit": limit}
        data = await self._request("search/album", params)
        return data.get("data", [])

    async def get_album(self, album_id: int) -> Dict[str, Any]:
        """
        Get detailed album information including tracks. The tracks listed here carry no disc
        number, position or ISRC, which get_album_tracks provides.
        """
        return await self._request(f"album/{album_id}")

    async def get_album_tracks(self, album_id: int) -> List[Dict[str, Any]]:
        """
        Every track of an album from album/{id}/tracks, each with its disk_number,
        track_position and isrc. Further pages are followed while Deezer names a next page.
        """
        tracks: List[Dict[str, Any]] = []
        while True:
            data = await self._request(
                f"album/{album_id}/tracks", {"limit": ALBUM_TRACK_PAGE_SIZE, "index": len(tracks)}
            )
            page = data.get("data", [])
            tracks.extend(page)
            if not page or not data.get("next"):
                return tracks

    async def search_track(self, query: str, limit: int = 25) -> List[Dict[str, Any]]:
        """
        Search for tracks by title
        """
        params = {"q": query, "limit": limit}
        data = await self._request("search/track", params)
        return data.get("data", [])

    async def get_track(self, track_id: int) -> Dict[str, Any]:
        """
        Get detailed track information
        """
        return await self._request(f"track/{track_id}")

    async def get_chart(self, limit: int = 50) -> Dict[str, Any]:
        """
        Get global charts (top tracks, albums, artists)
        """
        params = {"limit": limit}
        return await self._request("chart", params)

    async def get_chart_section(self, section: str, limit: int = 100, index: int = 0) -> List[Dict[str, Any]]:
        """
        One section of the global charts (tracks, albums or artists), from a position in the chart
        """
        data = await self._request(f"chart/0/{section}", {"limit": limit, "index": index})
        return data.get("data", [])

    async def get_genres(self) -> List[Dict[str, Any]]:
        """
        Get all music genres
        """
        data = await self._request("genre")
        return data.get("data", [])

    async def get_genre_artists(self, genre_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        """
        Get top artists for a specific genre
        """
        params = {"limit": limit}
        data = await self._request(f"genre/{genre_id}/artists", params)
        return data.get("data", [])

    async def get_radio_tracks(self, artist_id: int, limit: int = 40) -> List[Dict[str, Any]]:
        """
        Get radio/similar tracks based on an artist
        """
        params = {"limit": limit}
        data = await self._request(f"artist/{artist_id}/radio", params)
        return data.get("data", [])

    async def get_related_artists(self, artist_id: int, limit: int = 20) -> List[Dict[str, Any]]:
        """Artists Deezer lists as related to an artist, for music radio."""
        data = await self._request(f"artist/{artist_id}/related", {"limit": limit})
        return data.get("data", [])

    def parse_artist_data(self, deezer_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Parse Deezer artist data into our database format
        """
        return {
            "name": deezer_data.get("name"),
            "picture": deezer_data.get("picture"),
            "picture_medium": deezer_data.get("picture_medium"),
            "picture_big": deezer_data.get("picture_big"),
            "picture_xl": deezer_data.get("picture_xl"),
            "deezer_id": deezer_data.get("id"),
            "nb_album": deezer_data.get("nb_album"),
            "nb_fan": deezer_data.get("nb_fan"),
        }

    def parse_album_data(self, deezer_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Parse Deezer album data into our database format
        """
        artist = deezer_data.get("artist", {})
        genres_data = deezer_data.get("genres", {}).get("data", [])

        return {
            "title": deezer_data.get("title"),
            "cover": deezer_data.get("cover"),
            "cover_medium": deezer_data.get("cover_medium"),
            "cover_big": deezer_data.get("cover_big"),
            "cover_xl": deezer_data.get("cover_xl"),
            "release_date": self._parse_date(deezer_data.get("release_date")),
            "deezer_id": deezer_data.get("id"),
            "upc": deezer_data.get("upc"),
            "nb_tracks": deezer_data.get("nb_tracks"),
            "duration": deezer_data.get("duration"),
            "label": deezer_data.get("label"),
            "explicit_lyrics": deezer_data.get("explicit_lyrics", False),
            "record_type": deezer_data.get("record_type"),
            "artist_name": artist.get("name") if artist else None,
            "genres": genres_data if genres_data else None,
        }

    def parse_track_data(self, deezer_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Parse Deezer track data into our database format
        """
        artist = deezer_data.get("artist", {})
        album = deezer_data.get("album", {})

        return {
            "title": deezer_data.get("title"),
            "duration": deezer_data.get("duration"),
            "track_position": deezer_data.get("track_position"),
            "disk_number": deezer_data.get("disk_number"),
            "deezer_id": deezer_data.get("id"),
            "isrc": deezer_data.get("isrc"),
            "explicit_lyrics": deezer_data.get("explicit_lyrics", False),
            "preview": deezer_data.get("preview"),
            "artist_name": artist.get("name") if artist else None,
            "album_title": album.get("title") if album else None,
        }

    def _parse_date(self, date_str: Optional[str]) -> Optional[datetime]:
        """
        Parse Deezer date string to datetime
        Deezer uses YYYY-MM-DD format
        """
        if not date_str:
            return None
        try:
            return datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            return None


deezer_service = DeezerService()
