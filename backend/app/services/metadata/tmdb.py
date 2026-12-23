import time
from typing import List, Dict, Any, Optional
from datetime import date, datetime

from app.core.config import settings
from app.core.security import getSecretSetting
from app.core.cache import cacheGet, cacheSet, CACHE_TTL_SHORT, CACHE_TTL_LONG
from app.db import get_pool
from app.core.http_client import http_get
from app.services import metadata_cache
from app.services.metadata.extras import imageLanguages, parseMovieExtras, parseTvExtras

# TMDB release_dates type codes.
RELEASE_TYPE_THEATRICAL_LIMITED = 2
RELEASE_TYPE_THEATRICAL = 3
RELEASE_TYPE_DIGITAL = 4
RELEASE_TYPE_PHYSICAL = 5

# Region used for release dates when app_settings has no release_region value, and the
# first fallback when the configured region has no date of a given type.
DEFAULT_RELEASE_REGION = "US"

# Seconds the release_region setting is kept in memory before it is read again.
RELEASE_REGION_CACHE_SECONDS = 300


# Blocks appended to every movie and show detail request. Keywords, age ratings, videos and
# images feed the extra columns of app.services.metadata.extras. Images are limited to the
# release region's language, English and textless ones by include_image_language. A show's
# IMDb and TVDB ids come only in its external_ids block.
MOVIE_APPENDS = "credits,recommendations,release_dates,keywords,videos,images"
TV_APPENDS = "credits,recommendations,keywords,content_ratings,videos,images,external_ids"

# Most season blocks TMDB appends to one show request.
SEASONS_PER_REQUEST = 20


# app_settings key of the TMDB API key. TMDB_API_KEY in the environment applies when it is empty.
TMDB_API_KEY_SETTING = "tmdb_api_key"


async def tmdbApiKey(conn) -> Optional[str]:
    """The TMDB API key from app_settings, or from the environment when none is stored."""
    return await getSecretSetting(conn, TMDB_API_KEY_SETTING, settings.TMDB_API_KEY)


class TMDBService:
    """
    TMDB API service for fetching movie and TV show metadata
    Priority: Database setting > Environment variable > Embedded default
    """

    BASE_URL = "https://api.themoviedb.org/3"
    IMAGE_BASE_URL = "https://image.tmdb.org/t/p"

    def __init__(self):
        self.api_key = None
        self.releaseRegion = DEFAULT_RELEASE_REGION
        self.releaseRegionReadAt = 0.0

    async def _get_api_key(self) -> str:
        """
        Get TMDB API key with priority: Database > Environment > Embedded
        """
        if self.api_key:
            return self.api_key

        try:
            pool = await get_pool()
            async with pool.acquire() as conn:
                self.api_key = await tmdbApiKey(conn)
        except Exception as e:
            print(f"Error fetching TMDB API key from database: {e}")
            self.api_key = settings.TMDB_API_KEY
        if self.api_key:
            return self.api_key

        raise ValueError(
            "TMDB_API_KEY is required. Configure it in Settings page or set TMDB_API_KEY environment variable. "
            "Official Docker images have this embedded."
        )

    async def getReleaseRegion(self) -> str:
        """
        ISO 3166-1 country code whose release dates are stored on movies. Read from the
        release_region app setting, falling back to DEFAULT_RELEASE_REGION.
        """
        if time.monotonic() - self.releaseRegionReadAt < RELEASE_REGION_CACHE_SECONDS:
            return self.releaseRegion
        region = DEFAULT_RELEASE_REGION
        try:
            pool = await get_pool()
            async with pool.acquire() as conn:
                value = await conn.fetchval("SELECT value FROM app_settings WHERE key = 'release_region'")
                if isinstance(value, str) and value.strip():
                    region = value.strip().upper()
        except Exception as e:
            print(f"Error reading release_region setting, using {DEFAULT_RELEASE_REGION}: {e}")
        self.releaseRegion = region
        self.releaseRegionReadAt = time.monotonic()
        return region

    def invalidateReleaseRegion(self) -> None:
        """Force the next getReleaseRegion call to read the setting again."""
        self.releaseRegionReadAt = 0.0

    async def getCountries(self) -> List[Dict[str, str]]:
        """Countries TMDB has release dates for, as code and English name, sorted by name."""
        data = await self._request("configuration/countries", {}, ttl=CACHE_TTL_LONG)
        rows = data if isinstance(data, list) else []
        countries = [
            {"code": row["iso_3166_1"].upper(), "name": row.get("english_name") or row["iso_3166_1"]}
            for row in rows
            if isinstance(row, dict) and row.get("iso_3166_1")
        ]
        return sorted(countries, key=lambda country: country["name"])

    def _adaptive_ttl(self, endpoint: str, data: Dict[str, Any], default_ttl: int) -> int:
        """
        TTL tiered by content age for detail payloads. A movie released years ago
        never changes, so its details stay valid for days instead of an hour. An
        in-production show keeps the short TTL so new episodes appear promptly.
        """
        if endpoint.startswith("movie/") and isinstance(data.get("release_date"), str):
            return metadata_cache.tieredTtl(data.get("release_date"), default_ttl)
        if endpoint.startswith("tv/"):
            if data.get("in_production"):
                return default_ttl
            return metadata_cache.tieredTtl(data.get("last_air_date") or data.get("first_air_date"), default_ttl)
        return default_ttl

    async def _request(
        self, endpoint: str, params: Dict[str, Any] = None, ttl: int = CACHE_TTL_LONG
    ) -> Dict[str, Any]:
        """
        Make a request to TMDB API with two-tier caching: Dragonfly first, then the
        persistent metadata_cache table (survives restarts), then the network.
        A stale persistent row is served if TMDB itself is unreachable.
        ttl: Cache duration in seconds. Use CACHE_TTL_SHORT for detail pages, CACHE_TTL_LONG for lists/searches
        """
        if params is None:
            params = {}

        # Cache key excludes the API key so persisted entries survive key rotation.
        cache_key = f"tmdb:{endpoint}:{str(dict(sorted(params.items())))}"

        cached = await cacheGet(cache_key)
        if cached:
            return cached

        persisted = await metadata_cache.getFresh(cache_key)
        if persisted is not None:
            await cacheSet(cache_key, persisted, expire=ttl)
            return persisted

        api_key = await self._get_api_key()
        request_params = {**params, "api_key": api_key}

        try:
            response = await http_get(f"{self.BASE_URL}/{endpoint}", params=request_params)
            response.raise_for_status()
            data = response.json()
        except Exception:
            # Provider unreachable: an expired persistent row is better than an error.
            stale = await metadata_cache.getStale(cache_key)
            if stale is not None:
                return stale
            raise

        effective_ttl = self._adaptive_ttl(endpoint, data, ttl)
        await cacheSet(cache_key, data, expire=effective_ttl)
        await metadata_cache.setCached(cache_key, "tmdb", data, effective_ttl)
        return data

    async def search_movie(self, query: str, year: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        Search for movies by title
        """
        params = {"query": query, "include_adult": False}
        if year:
            params["year"] = year

        data = await self._request("search/movie", params)
        return data.get("results", [])

    async def get_movie(self, tmdb_id: int) -> Dict[str, Any]:
        """
        Get detailed movie information
        """
        region = await self.getReleaseRegion()
        params = {"append_to_response": MOVIE_APPENDS, "include_image_language": imageLanguages(region)}
        return await self._request(f"movie/{tmdb_id}", params, ttl=CACHE_TTL_SHORT)

    async def search_tv(self, query: str, year: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        Search for TV shows by title
        """
        params = {"query": query, "include_adult": False}
        if year:
            params["first_air_date_year"] = year

        data = await self._request("search/tv", params)
        return data.get("results", [])

    async def get_tv(self, tmdb_id: int) -> Dict[str, Any]:
        """
        Get detailed TV show information
        """
        region = await self.getReleaseRegion()
        params = {"append_to_response": TV_APPENDS, "include_image_language": imageLanguages(region)}
        return await self._request(f"tv/{tmdb_id}", params, ttl=CACHE_TTL_SHORT)

    async def getTvTitles(self, tmdbId: int) -> List[str]:
        """The names a show goes by in other countries, as TMDB lists them."""
        data = await self._request(f"tv/{int(tmdbId)}/alternative_titles")
        return list(dict.fromkeys(entry["title"] for entry in data.get("results") or [] if entry.get("title")))

    async def get_tv_season(self, tmdb_id: int, season_number: int) -> Dict[str, Any]:
        """
        Get TV show season details including episodes
        """
        return await self._request(f"tv/{tmdb_id}/season/{season_number}", ttl=CACHE_TTL_SHORT)

    async def get_tv_seasons(self, tmdb_id: int, season_numbers: List[int]) -> Dict[int, Dict[str, Any]]:
        """
        Several seasons of a show with their episodes, keyed by season number. TMDB appends up to
        SEASONS_PER_REQUEST seasons to one show request, so a long show costs a few requests
        instead of one per season. A season TMDB leaves out of its answer is missing from the result.
        """
        seasons: Dict[int, Dict[str, Any]] = {}
        numbers = list(dict.fromkeys(season_numbers))
        for start in range(0, len(numbers), SEASONS_PER_REQUEST):
            chunk = numbers[start : start + SEASONS_PER_REQUEST]
            appends = ",".join(f"season/{number}" for number in chunk)
            data = await self._request(f"tv/{tmdb_id}", {"append_to_response": appends}, ttl=CACHE_TTL_SHORT)
            for number in chunk:
                season = data.get(f"season/{number}")
                if isinstance(season, dict):
                    seasons[number] = season
        return seasons

    async def findByImdbId(self, imdbId: str, kind: str) -> List[Dict[str, Any]]:
        """The TMDB movies or shows an IMDb id such as tt0133093 names, as search results. kind is movie or tv."""
        data = await self._request(f"find/{imdbId}", {"external_source": "imdb_id"})
        return data.get(f"{kind}_results") or []

    async def getPerson(self, personId: int) -> Dict[str, Any]:
        """
        A person's details with their movie and TV filmography in combined_credits.
        """
        return await self._request(f"person/{int(personId)}", {"append_to_response": "combined_credits"})

    async def get_trending(self, media_type: str = "all", time_window: str = "week") -> List[Dict[str, Any]]:
        """
        Get trending media (all, movie, tv)
        """
        data = await self._request(f"trending/{media_type}/{time_window}")
        return data.get("results", [])

    async def get_popular(self, media_type: str = "movie", page: int = 1) -> List[Dict[str, Any]]:
        """
        Get popular movies or TV shows, one page of results at a time
        """
        data = await self._request(f"{media_type}/popular", {"page": page} if page > 1 else None)
        return data.get("results", [])

    async def get_upcoming(self) -> List[Dict[str, Any]]:
        """
        Get upcoming movies
        """
        data = await self._request("movie/upcoming")
        return data.get("results", [])

    async def get_top_rated(self, media_type: str = "movie") -> List[Dict[str, Any]]:
        """
        Get top rated movies or TV shows
        """
        data = await self._request(f"{media_type}/top_rated")
        return data.get("results", [])

    async def discover_movies(
        self,
        sort_by: str = "popularity.desc",
        genres: Optional[List[int]] = None,
        year: Optional[int] = None,
        min_rating: Optional[float] = None,
        page: int = 1,
    ) -> Dict[str, Any]:
        """
        Discover movies with filters
        """
        params = {
            "sort_by": sort_by,
            "page": page,
            "include_adult": False,
        }

        if genres:
            params["with_genres"] = ",".join(map(str, genres))
        if year:
            params["primary_release_year"] = year
        if min_rating:
            params["vote_average.gte"] = min_rating

        return await self._request("discover/movie", params)

    async def discover_tv(
        self,
        sort_by: str = "popularity.desc",
        genres: Optional[List[int]] = None,
        year: Optional[int] = None,
        min_rating: Optional[float] = None,
        page: int = 1,
    ) -> Dict[str, Any]:
        """
        Discover TV shows with filters
        """
        params = {
            "sort_by": sort_by,
            "page": page,
            "include_adult": False,
        }

        if genres:
            params["with_genres"] = ",".join(map(str, genres))
        if year:
            params["first_air_date_year"] = year
        if min_rating:
            params["vote_average.gte"] = min_rating

        return await self._request("discover/tv", params)

    async def get_movie_collection(self, collection_id: int) -> Dict[str, Any]:
        """
        Get collection details (e.g., MCU, Star Wars)
        """
        return await self._request(f"collection/{collection_id}")

    def get_image_url(self, path: str, size: str = "original") -> str:
        """
        Generate full TMDB image URL
        Sizes: w92, w154, w185, w342, w500, w780, original
        """
        if not path:
            return ""
        return f"{self.IMAGE_BASE_URL}/{size}{path}"

    def _parse_genres(self, genres: list) -> list:
        """
        Extract genre names from TMDB genres list.
        Returns a list for JSONB storage (asyncpg handles serialization).
        """
        if not genres:
            return []
        return [g.get("name") for g in genres if g.get("name")]

    def parseReleaseDates(self, tmdb_data: Dict[str, Any], region: Optional[str] = None) -> Dict[str, Optional[date]]:
        """
        Digital, physical and theatrical dates from a movie's release_dates block. Each type
        takes the earliest date in the region, then in DEFAULT_RELEASE_REGION, then the
        earliest in any country. Theatrical falls back to a limited theatrical release.
        """
        region = (region or self.releaseRegion or DEFAULT_RELEASE_REGION).upper()
        datesByCountry: Dict[str, Dict[int, date]] = {}
        for countryEntry in (tmdb_data.get("release_dates") or {}).get("results") or []:
            country = (countryEntry.get("iso_3166_1") or "").upper()
            typeDates = datesByCountry.setdefault(country, {})
            for release in countryEntry.get("release_dates") or []:
                releaseType = release.get("type")
                releaseDay = self._parse_release_day(release.get("release_date"))
                if releaseType is None or releaseDay is None:
                    continue
                if releaseType not in typeDates or releaseDay < typeDates[releaseType]:
                    typeDates[releaseType] = releaseDay

        def pickDate(releaseType: int) -> Optional[date]:
            for country in (region, DEFAULT_RELEASE_REGION):
                found = datesByCountry.get(country, {}).get(releaseType)
                if found:
                    return found
            anyCountry = [d[releaseType] for d in datesByCountry.values() if releaseType in d]
            return min(anyCountry) if anyCountry else None

        return {
            "digital_release_date": pickDate(RELEASE_TYPE_DIGITAL),
            "physical_release_date": pickDate(RELEASE_TYPE_PHYSICAL),
            "theatrical_release_date": pickDate(RELEASE_TYPE_THEATRICAL) or pickDate(RELEASE_TYPE_THEATRICAL_LIMITED),
        }

    def _parse_release_day(self, value: Optional[str]) -> Optional[date]:
        """Calendar day of a release_dates timestamp such as 2024-03-01T00:00:00.000Z."""
        if not value or len(value) < 10:
            return None
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None

    def parse_movie_data(self, tmdb_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Parse TMDB movie data into our database format.
        Returns native Python types for JSONB fields (asyncpg handles serialization).
        Release dates by type are included only when the payload carries release_dates, and
        the keyword, rating, studio, people and trailer columns only when it carries keywords and videos.
        The title logo column is included only when it carries images.
        """
        parsed = {
            "title": tmdb_data.get("title"),
            "original_title": tmdb_data.get("original_title"),
            "overview": tmdb_data.get("overview"),
            "poster_path": tmdb_data.get("poster_path"),
            "backdrop_path": tmdb_data.get("backdrop_path"),
            "release_date": self._parse_date(tmdb_data.get("release_date")),
            "genres": self._parse_genres(tmdb_data.get("genres", [])),
            "rating": tmdb_data.get("vote_average"),
            "vote_count": tmdb_data.get("vote_count"),
            "popularity": tmdb_data.get("popularity"),
            "tmdb_id": tmdb_data.get("id"),
            "imdb_id": tmdb_data.get("imdb_id") or tmdb_data.get("external_ids", {}).get("imdb_id"),
            "runtime": tmdb_data.get("runtime"),
            "tagline": tmdb_data.get("tagline"),
            # TMDB's release status (Released, In Production). Kinora's own state stays in status.
            "metadata_status": tmdb_data.get("status"),
            "production_companies": tmdb_data.get("production_companies", []),
            "production_countries": tmdb_data.get("production_countries", []),
            "spoken_languages": tmdb_data.get("spoken_languages", []),
            "collection_id": (
                tmdb_data.get("belongs_to_collection", {}).get("id")
                if tmdb_data.get("belongs_to_collection")
                else None
            ),
            "collection_name": (
                tmdb_data.get("belongs_to_collection", {}).get("name")
                if tmdb_data.get("belongs_to_collection")
                else None
            ),
        }
        if "release_dates" in tmdb_data:
            parsed.update(self.parseReleaseDates(tmdb_data))
        parsed.update(parseMovieExtras(tmdb_data))
        return parsed

    def parse_tv_data(self, tmdb_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Parse TMDB TV show data into our database format.
        Returns native Python types for JSONB fields (asyncpg handles serialization).
        The keyword, rating, studio, people and trailer columns are included only when the
        payload carries keywords and content_ratings, and the title logo only when it carries images.
        """
        parsed = {
            "title": tmdb_data.get("name"),
            "original_title": tmdb_data.get("original_name"),
            "overview": tmdb_data.get("overview"),
            "poster_path": tmdb_data.get("poster_path"),
            "backdrop_path": tmdb_data.get("backdrop_path"),
            "release_date": self._parse_date(tmdb_data.get("first_air_date")),
            "genres": self._parse_genres(tmdb_data.get("genres", [])),
            "rating": tmdb_data.get("vote_average"),
            "vote_count": tmdb_data.get("vote_count"),
            "popularity": tmdb_data.get("popularity"),
            "tmdb_id": tmdb_data.get("id"),
            "imdb_id": tmdb_data.get("external_ids", {}).get("imdb_id"),
            "tvdb_id": tmdb_data.get("external_ids", {}).get("tvdb_id"),
            "number_of_seasons": tmdb_data.get("number_of_seasons"),
            "number_of_episodes": tmdb_data.get("number_of_episodes"),
            "episode_run_time": tmdb_data.get("episode_run_time", []),
            "networks": tmdb_data.get("networks", []),
            "production_companies": tmdb_data.get("production_companies", []),
            "first_air_date": self._parse_date(tmdb_data.get("first_air_date")),
            "last_air_date": self._parse_date(tmdb_data.get("last_air_date")),
            "in_production": tmdb_data.get("in_production", False),
            # TMDB's airing status (Returning Series, Ended). Kinora's own state stays in status.
            "metadata_status": tmdb_data.get("status"),
        }
        parsed.update(parseTvExtras(tmdb_data))
        return parsed

    def _parse_date(self, date_str: Optional[str]) -> Optional[datetime]:
        """
        Parse TMDB date string to datetime
        """
        if not date_str:
            return None
        try:
            return datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            return None


tmdb_service = TMDBService()
