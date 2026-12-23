import hashlib
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone

from app.core.cache import cacheGet, cacheSet, CACHE_TTL_SHORT, CACHE_TTL_LONG
from app.core.http_client import http_post
from app.services import metadata_cache
from app.services.metadata.extras import parseAnimeExtras

STAFF_QUERY = """
query ($id: Int) {
  Staff(id: $id) {
    id
    name { full }
    image { large }
    description(asHtml: false)
    characterMedia(sort: START_DATE_DESC, perPage: 50) {
      edges {
        characterRole
        node { id type format title { romaji english } startDate { year } coverImage { large } popularity }
        characters { name { full } }
      }
    }
    staffMedia(sort: START_DATE_DESC, perPage: 50, type: ANIME) {
      edges {
        staffRole
        node { id type format title { romaji english } startDate { year } coverImage { large } popularity }
      }
    }
  }
}
"""


EPISODE_SCHEDULE_QUERY = """
query ($id: Int, $page: Int) {
  Media(id: $id, type: ANIME) {
    episodes
    status
    nextAiringEpisode { episode }
    airingSchedule(page: $page, perPage: 50) {
      pageInfo { hasNextPage }
      nodes { episode airingAt }
    }
  }
}
"""

TITLES_QUERY = """
query ($id: Int) {
  Media(id: $id, type: ANIME) {
    title { romaji english native }
    synonyms
  }
}
"""

# Pages of an airing schedule read at most, fifty episodes each.
SCHEDULE_MAX_PAGES = 40


class AnilistService:
    """
    Anilist GraphQL API service for fetching anime metadata
    """

    API_URL = "https://graphql.anilist.co"

    async def _query(self, query: str, variables: Dict[str, Any] = None, ttl: int = CACHE_TTL_LONG) -> Dict[str, Any]:
        """
        Execute a GraphQL query against Anilist with two-tier caching: Dragonfly
        first, then the persistent metadata_cache table, then the network. A stale
        persistent row is served if Anilist is unreachable.
        ttl: Cache duration in seconds. Use CACHE_TTL_SHORT for detail pages, CACHE_TTL_LONG for lists/searches
        """
        if variables is None:
            variables = {}

        # Digest of the full query text so distinct queries never collide.
        query_digest = hashlib.sha1(query.encode("utf-8")).hexdigest()[:16]
        cache_key = f"anilist:{query_digest}:{str(dict(sorted(variables.items())))}"

        cached = await cacheGet(cache_key)
        if cached:
            return cached

        persisted = await metadata_cache.getFresh(cache_key)
        if persisted is not None:
            await cacheSet(cache_key, persisted, expire=ttl)
            return persisted

        try:
            response = await http_post(
                self.API_URL,
                json={"query": query, "variables": variables},
                headers={"Content-Type": "application/json", "Accept": "application/json"},
            )
            response.raise_for_status()
            data = response.json()
        except Exception:
            stale = await metadata_cache.getStale(cache_key)
            if stale is not None:
                return stale
            raise

        if "errors" in data:
            raise Exception(f"Anilist API error: {data['errors']}")

        await cacheSet(cache_key, data["data"], expire=ttl)
        await metadata_cache.setCached(cache_key, "anilist", data["data"], ttl)
        return data["data"]

    async def search_anime(self, query: str, year: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        Search for anime by title
        """
        gql_query = """
        query ($search: String, $seasonYear: Int) {
          Page(page: 1, perPage: 20) {
            media(search: $search, type: ANIME, seasonYear: $seasonYear, sort: POPULARITY_DESC) {
              id
              idMal
              title {
                romaji
                english
                native
              }
              coverImage {
                large
                extraLarge
              }
              bannerImage
              startDate {
                year
                month
                day
              }
              endDate {
                year
                month
                day
              }
              description
              episodes
              duration
              genres
              averageScore
              popularity
              seasonYear
              season
              format
              source
              studios {
                nodes {
                  name
                }
              }
              isAdult
            }
          }
        }
        """

        variables = {"search": query}
        if year:
            variables["seasonYear"] = year

        data = await self._query(gql_query, variables)
        return data.get("Page", {}).get("media", [])

    async def get_anime(self, anilist_id: int) -> Dict[str, Any]:
        """
        Get detailed anime information
        """
        gql_query = """
        query ($id: Int) {
          Media(id: $id, type: ANIME) {
            id
            idMal
            title {
              romaji
              english
              native
            }
            coverImage {
              large
              extraLarge
            }
            bannerImage
            startDate {
              year
              month
              day
            }
            endDate {
              year
              month
              day
            }
            description
            episodes
            duration
            genres
            averageScore
            popularity
            seasonYear
            season
            format
            source
            status
            studios {
              nodes {
                name
              }
            }
            isAdult
            characters(perPage: 10, sort: ROLE) {
              nodes {
                id
                name {
                  full
                }
                image {
                  large
                }
              }
            }
            staff(perPage: 5, sort: RELEVANCE) {
              nodes {
                id
                name {
                  full
                }
                primaryOccupations
              }
            }
            relations {
              edges {
                relationType
                node {
                  id
                  type
                  format
                  status
                  title {
                    romaji
                    english
                  }
                  coverImage {
                    large
                  }
                  episodes
                  seasonYear
                  season
                }
              }
            }
            recommendations(perPage: 6, sort: RATING_DESC) {
              nodes {
                mediaRecommendation {
                  id
                  title {
                    romaji
                    english
                  }
                  coverImage {
                    large
                  }
                  bannerImage
                }
              }
            }
            externalLinks {
              url
              site
            }
            tags {
              name
              rank
              isMediaSpoiler
              isGeneralSpoiler
              isAdult
            }
            trailer {
              id
              site
            }
            directorStaff: staff(perPage: 25, sort: RELEVANCE) {
              edges {
                role
                node {
                  id
                  name {
                    full
                  }
                }
              }
            }
            castCharacters: characters(perPage: 20, sort: [ROLE, RELEVANCE]) {
              edges {
                role
                node {
                  id
                  name {
                    full
                  }
                  image {
                    large
                  }
                }
                voiceActors(language: JAPANESE, sort: RELEVANCE) {
                  id
                  name {
                    full
                  }
                  image {
                    large
                  }
                }
              }
            }
          }
        }
        """

        data = await self._query(gql_query, {"id": anilist_id}, ttl=CACHE_TTL_SHORT)
        return data.get("Media", {})

    async def get_trending(self, page: int = 1, per_page: int = 20) -> List[Dict[str, Any]]:
        """
        Get trending anime
        """
        gql_query = """
        query ($page: Int, $perPage: Int) {
          Page(page: $page, perPage: $perPage) {
            media(type: ANIME, sort: TRENDING_DESC) {
              id
              idMal
              title {
                romaji
                english
                native
              }
              coverImage {
                large
                extraLarge
              }
              bannerImage
              startDate {
                year
                month
                day
              }
              description
              averageScore
              popularity
              episodes
              seasonYear
              season
              genres
            }
          }
        }
        """

        data = await self._query(gql_query, {"page": page, "perPage": per_page})
        return data.get("Page", {}).get("media", [])

    async def get_popular(self, page: int = 1, per_page: int = 20) -> List[Dict[str, Any]]:
        """
        Get popular anime
        """
        gql_query = """
        query ($page: Int, $perPage: Int) {
          Page(page: $page, perPage: $perPage) {
            media(type: ANIME, sort: POPULARITY_DESC) {
              id
              idMal
              title {
                romaji
                english
                native
              }
              coverImage {
                large
                extraLarge
              }
              bannerImage
              startDate {
                year
                month
                day
              }
              description
              averageScore
              popularity
              episodes
              seasonYear
              season
              genres
            }
          }
        }
        """

        data = await self._query(gql_query, {"page": page, "perPage": per_page})
        return data.get("Page", {}).get("media", [])

    async def get_top_rated(self, page: int = 1, per_page: int = 20) -> List[Dict[str, Any]]:
        """
        Get the highest scored anime. Sorted by score rather than popularity, so it
        answers the same question the TMDB top rated lists do for film and television.
        """
        gql_query = """
        query ($page: Int, $perPage: Int) {
          Page(page: $page, perPage: $perPage) {
            media(type: ANIME, sort: SCORE_DESC) {
              id
              idMal
              title {
                romaji
                english
                native
              }
              coverImage {
                large
                extraLarge
              }
              bannerImage
              startDate {
                year
                month
                day
              }
              description
              averageScore
              popularity
              episodes
              seasonYear
              season
              genres
            }
          }
        }
        """

        data = await self._query(gql_query, {"page": page, "perPage": per_page})
        return data.get("Page", {}).get("media", [])

    async def get_upcoming(self, page: int = 1, per_page: int = 20) -> List[Dict[str, Any]]:
        """
        Get upcoming anime for next season
        """
        gql_query = """
        query ($page: Int, $perPage: Int) {
          Page(page: $page, perPage: $perPage) {
            media(type: ANIME, status: NOT_YET_RELEASED, sort: POPULARITY_DESC) {
              id
              idMal
              title {
                romaji
                english
              }
              coverImage {
                large
              }
              averageScore
              popularity
              episodes
              seasonYear
              season
            }
          }
        }
        """

        data = await self._query(gql_query, {"page": page, "perPage": per_page})
        return data.get("Page", {}).get("media", [])

    async def get_by_genre(self, genre: str, page: int = 1, per_page: int = 20) -> List[Dict[str, Any]]:
        """
        Get anime by genre
        """
        gql_query = """
        query ($page: Int, $perPage: Int, $genre: String) {
          Page(page: $page, perPage: $perPage) {
            media(type: ANIME, genre: $genre, sort: POPULARITY_DESC) {
              id
              idMal
              title {
                romaji
                english
                native
              }
              coverImage {
                large
                extraLarge
              }
              bannerImage
              startDate {
                year
                month
                day
              }
              description
              averageScore
              popularity
              episodes
              seasonYear
              season
              genres
            }
          }
        }
        """

        data = await self._query(gql_query, {"page": page, "perPage": per_page, "genre": genre})
        return data.get("Page", {}).get("media", [])

    async def getStaff(self, staffId: int) -> Dict[str, Any]:
        """
        A staff member's details with their anime filmography, voice roles in characterMedia and
        staff roles in staffMedia. An unknown id gives an empty dict.
        """
        data = await self._query(STAFF_QUERY, {"id": int(staffId)})
        return (data or {}).get("Staff") or {}

    async def getTitles(self, anilistId: int) -> List[str]:
        """The romaji, English and native titles of an anime and its synonyms."""
        data = await self._query(TITLES_QUERY, {"id": int(anilistId)})
        media = (data or {}).get("Media") or {}
        titles = [*(media.get("title") or {}).values(), *(media.get("synonyms") or [])]
        return list(dict.fromkeys(title for title in titles if isinstance(title, str) and title))

    async def getEpisodeSchedule(self, anilistId: int) -> Dict[str, Any]:
        """
        An anime's episode count, airing status, next airing episode and the air date of each
        scheduled episode, as {episodes, status, nextEpisode, airDates}. airDates maps episode
        numbers to dates. Pages of the schedule are read until AniList reports no more, at most
        SCHEDULE_MAX_PAGES of them.
        """
        airDates: Dict[int, Any] = {}
        episodes = None
        status = None
        nextEpisode = None
        for page in range(1, SCHEDULE_MAX_PAGES + 1):
            data = await self._query(EPISODE_SCHEDULE_QUERY, {"id": int(anilistId), "page": page}, ttl=CACHE_TTL_SHORT)
            media = (data or {}).get("Media") or {}
            episodes = media.get("episodes")
            status = media.get("status")
            nextEpisode = (media.get("nextAiringEpisode") or {}).get("episode")
            schedule = media.get("airingSchedule") or {}
            for node in schedule.get("nodes") or []:
                if node.get("episode") is not None and node.get("airingAt"):
                    airDates[int(node["episode"])] = datetime.fromtimestamp(int(node["airingAt"]), timezone.utc).date()
            if not (schedule.get("pageInfo") or {}).get("hasNextPage"):
                break
        return {"episodes": episodes, "status": status, "nextEpisode": nextEpisode, "airDates": airDates}

    async def get_all_related_seasons(self, anilist_id: int, visited: set = None) -> List[Dict[str, Any]]:
        """
        Recursively fetch all related seasons (sequels and prequels) for an anime.
        Returns list of AniList IDs and basic info for all related entries in the series.
        """
        if visited is None:
            visited = set()

        if anilist_id in visited:
            return []

        visited.add(anilist_id)
        related = []

        try:
            anime_data = await self.get_anime(anilist_id)
            relations = anime_data.get("relations", {}).get("edges", [])

            for edge in relations:
                relation_type = edge.get("relationType")
                node = edge.get("node", {})

                # Follow SEQUEL and PREQUEL relations for ANIME type (TV format only, skip movies/OVAs)
                if relation_type in ("SEQUEL", "PREQUEL") and node.get("type") == "ANIME":
                    node_format = node.get("format")
                    # Only include TV series, not movies, OVAs, ONAs, specials
                    if node_format in ("TV", "TV_SHORT"):
                        related_id = node.get("id")
                        if related_id and related_id not in visited:
                            related.append(
                                {
                                    "anilist_id": related_id,
                                    "title": node.get("title", {}).get("english")
                                    or node.get("title", {}).get("romaji"),
                                    "format": node_format,
                                    "episodes": node.get("episodes"),
                                    "season_year": node.get("seasonYear"),
                                    "season": node.get("season"),
                                }
                            )
                            # Recursively get related entries
                            nested_related = await self.get_all_related_seasons(related_id, visited)
                            related.extend(nested_related)

        except Exception as e:
            print(f"Error fetching related seasons for {anilist_id}: {e}")

        return related

    def parse_anime_data(self, anilist_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Parse Anilist data into our database format
        """
        title_obj = anilist_data.get("title", {})
        title = title_obj.get("english") or title_obj.get("romaji") or title_obj.get("native")
        original_title = title_obj.get("romaji")

        start_date = self._parse_anilist_date(anilist_data.get("startDate"))

        studios = [studio.get("name") for studio in anilist_data.get("studios", {}).get("nodes", [])]

        parsed = {
            "title": title,
            "original_title": original_title,
            "overview": self._clean_description(anilist_data.get("description")),
            "poster_path": anilist_data.get("coverImage", {}).get("extraLarge")
            or anilist_data.get("coverImage", {}).get("large"),
            "backdrop_path": anilist_data.get("bannerImage"),
            "release_date": start_date,
            "genres": [{"name": genre} for genre in anilist_data.get("genres", [])],
            "rating": (
                anilist_data.get("averageScore") / 10 if anilist_data.get("averageScore") else None
            ),  # Convert to 0-10 scale
            "vote_count": None,  # Anilist doesn't provide this
            "popularity": anilist_data.get("popularity"),
            "anilist_id": anilist_data.get("id"),
            "mal_id": anilist_data.get("idMal"),
            "episodes": anilist_data.get("episodes"),
            "duration": anilist_data.get("duration"),
            "season_year": anilist_data.get("seasonYear"),
            "season_period": anilist_data.get("season"),
            "format": anilist_data.get("format"),
            "source": anilist_data.get("source"),
            "studios": studios,
            "is_adult": anilist_data.get("isAdult", False),
            # AniList's airing status (RELEASING, FINISHED). Kinora's own state stays in status.
            "metadata_status": anilist_data.get("status"),
        }
        # Keywords, the adult rating, directors, cast and trailer when the payload carries tags.
        parsed.update(parseAnimeExtras(anilist_data))
        return parsed

    def _parse_anilist_date(self, date_obj: Optional[Dict[str, int]]) -> Optional[datetime]:
        """
        Parse Anilist date object to datetime
        """
        if not date_obj:
            return None

        year = date_obj.get("year")
        month = date_obj.get("month") or 1
        day = date_obj.get("day") or 1

        if not year:
            return None

        try:
            return datetime(year, month, day)
        except ValueError:
            return None

    def _clean_description(self, description: Optional[str]) -> Optional[str]:
        """
        Clean HTML tags from Anilist description
        """
        if not description:
            return None

        import re

        clean = re.sub("<.*?>", "", description)
        return clean.strip()


anilist_service = AnilistService()
