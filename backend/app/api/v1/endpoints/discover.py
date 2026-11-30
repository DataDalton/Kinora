import asyncio

from fastapi import APIRouter, BackgroundTasks, Depends
from typing import List, Dict, Any
from app.api.v1.endpoints.auth import get_current_user
from app.schemas.user import User
from app.services.metadata.tmdb import tmdb_service
from app.services.metadata.anilist import anilist_service
from app.services.metadata.deezer import deezer_service

router = APIRouter()


async def _prefetch_visible_details(results: List[Dict[str, Any]]) -> None:
    """
    Warm the detail caches for the first cards of a browse page so clicking one
    answers locally. Runs after the response is sent, through the normal cached
    service methods.
    """
    try:
        fetchers = []
        movie_count = 0
        show_count = 0
        anime_count = 0
        for item in results:
            item_type = item.get("media_type")
            item_id = item.get("id")
            if not item_id:
                continue
            if item_type == "movie" and movie_count < 6:
                fetchers.append(tmdb_service.get_movie(item_id))
                movie_count += 1
            elif item_type in ("show", "tv") and show_count < 6:
                fetchers.append(tmdb_service.get_tv(item_id))
                show_count += 1
            elif item_type == "anime" and anime_count < 3:
                fetchers.append(anilist_service.get_anime(item_id))
                anime_count += 1
        if fetchers:
            await asyncio.gather(*fetchers, return_exceptions=True)
    except Exception as e:
        print(f"Discover detail prefetch error: {e}")


# TMDB names the television endpoint "tv" while the rest of the app says "show".
_TMDB_TRENDING_TYPES = {"all": "all", "movie": "movie", "show": "tv", "tv": "tv"}


def _format_anilist_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Shape AniList media into the same card structure the TMDB rows return."""
    formatted = []
    for anime in items:
        title = anime.get("title", {})
        anime_title = title.get("english") or title.get("romaji")

        start_date = anilist_service._parse_anilist_date(anime.get("startDate"))
        release_date_str = start_date.strftime("%Y-%m-%d") if start_date else None

        formatted.append(
            {
                "id": anime.get("id"),
                "title": anime_title,
                "name": anime_title,
                "poster_path": anime.get("coverImage", {}).get("large"),
                "backdrop_path": anime.get("bannerImage"),
                "vote_average": anime.get("averageScore") / 10 if anime.get("averageScore") else 0,
                "release_date": release_date_str,
                "media_type": "anime",
                "anilist_id": anime.get("id"),
            }
        )
    return formatted


@router.get("/trending")
async def get_trending(
    background_tasks: BackgroundTasks,
    media_type: str = "all",
    time_window: str = "week",
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Get trending media. Film and television come from TMDB, anime from AniList, which
    is the only one of the two that carries it.
    """
    try:
        if media_type == "anime":
            anime_results = await anilist_service.get_trending(per_page=20)
            formatted_anime = _format_anilist_items(anime_results)
            background_tasks.add_task(_prefetch_visible_details, formatted_anime)
            return {"results": formatted_anime}

        # An unmapped value would reach TMDB as a URL segment it rejects.
        tmdb_type = _TMDB_TRENDING_TYPES.get(media_type, "all")
        results = await tmdb_service.get_trending(tmdb_type, time_window)

        formatted_results = []
        for item in results:
            # TMDB labels television "tv", the rest of the app says "show".
            item_type = item.get("media_type", media_type)
            if item_type == "tv":
                item_type = "show"
            formatted_results.append(
                {
                    "id": item.get("id"),
                    "title": item.get("title") or item.get("name"),
                    "name": item.get("name") or item.get("title"),
                    "poster_path": item.get("poster_path"),
                    "backdrop_path": item.get("backdrop_path"),
                    "vote_average": item.get("vote_average", 0),
                    "release_date": item.get("release_date"),
                    "first_air_date": item.get("first_air_date"),
                    "media_type": item_type,
                }
            )

        background_tasks.add_task(_prefetch_visible_details, formatted_results)

        return {"results": formatted_results}
    except Exception as e:
        print(f"Error fetching trending: {e}")
        return {"results": []}


@router.get("/popular")
async def get_popular(
    background_tasks: BackgroundTasks,
    media_type: str = "all",
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Get popular media from TMDB and Anilist
    """
    try:
        all_results = []

        if media_type in ["all", "movie"]:
            movie_results = await tmdb_service.get_popular("movie")
            for movie in movie_results:
                all_results.append(
                    {
                        "id": movie.get("id"),
                        "title": movie.get("title"),
                        "name": movie.get("title"),
                        "poster_path": movie.get("poster_path"),
                        "backdrop_path": movie.get("backdrop_path"),
                        "vote_average": movie.get("vote_average", 0),
                        "release_date": movie.get("release_date"),
                        "media_type": "movie",
                    }
                )

        if media_type in ["all", "show", "tv"]:
            show_results = await tmdb_service.get_popular("tv")
            for show in show_results:
                all_results.append(
                    {
                        "id": show.get("id"),
                        "title": show.get("name"),
                        "name": show.get("name"),
                        "poster_path": show.get("poster_path"),
                        "backdrop_path": show.get("backdrop_path"),
                        "vote_average": show.get("vote_average", 0),
                        "first_air_date": show.get("first_air_date"),
                        "media_type": "show",
                    }
                )

        if media_type in ["all", "anime"]:
            # Sorted by popularity to match what the TMDB popular lists return. This
            # previously read the trending list, which answers a different question.
            anime_results = await anilist_service.get_popular(per_page=20)
            all_results.extend(_format_anilist_items(anime_results))

        all_results.sort(key=lambda x: x.get("vote_average", 0), reverse=True)

        background_tasks.add_task(_prefetch_visible_details, all_results)

        return {"results": all_results}
    except Exception as e:
        print(f"Error fetching popular: {e}")
        return {"results": []}


@router.get("/upcoming")
async def get_upcoming(
    media_type: str = "movie",
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Get upcoming releases. Movies come from TMDB, anime from AniList's next season.
    """
    try:
        if media_type == "anime":
            anime_results = await anilist_service.get_upcoming(per_page=20)
            return {"results": _format_anilist_items(anime_results)}

        results = await tmdb_service.get_upcoming()

        formatted_results = []
        for movie in results:
            formatted_results.append(
                {
                    "id": movie.get("id"),
                    "title": movie.get("title"),
                    "name": movie.get("title"),
                    "poster_path": movie.get("poster_path"),
                    "backdrop_path": movie.get("backdrop_path"),
                    "vote_average": movie.get("vote_average", 0),
                    "release_date": movie.get("release_date"),
                    "media_type": "movie",
                }
            )

        return {"results": formatted_results}
    except Exception as e:
        print(f"Error fetching upcoming: {e}")
        return {"results": []}


@router.get("/top-rated")
async def get_top_rated(
    media_type: str = "all",
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Get top rated media from TMDB
    """
    try:
        all_results = []

        if media_type in ["all", "movie"]:
            movie_results = await tmdb_service.get_top_rated("movie")
            for movie in movie_results:
                all_results.append(
                    {
                        "id": movie.get("id"),
                        "title": movie.get("title"),
                        "name": movie.get("title"),
                        "poster_path": movie.get("poster_path"),
                        "backdrop_path": movie.get("backdrop_path"),
                        "vote_average": movie.get("vote_average", 0),
                        "release_date": movie.get("release_date"),
                        "media_type": "movie",
                    }
                )

        if media_type in ["all", "show", "tv"]:
            show_results = await tmdb_service.get_top_rated("tv")
            for show in show_results:
                all_results.append(
                    {
                        "id": show.get("id"),
                        "title": show.get("name"),
                        "name": show.get("name"),
                        "poster_path": show.get("poster_path"),
                        "backdrop_path": show.get("backdrop_path"),
                        "vote_average": show.get("vote_average", 0),
                        "first_air_date": show.get("first_air_date"),
                        "media_type": "show",
                    }
                )

        if media_type in ["all", "anime"]:
            anime_results = await anilist_service.get_top_rated(per_page=20)
            all_results.extend(_format_anilist_items(anime_results))

        return {"results": all_results}
    except Exception as e:
        print(f"Error fetching top rated: {e}")
        return {"results": []}


# The genres Discover offers, in the order it shows them, with the TMDB movie and TV genre ids
# and the AniList genre each one searches, the short label for its row and the title and text
# of its own page.
GENRES = {
    "action": {
        "tmdb_movie": [28],
        "tmdb_tv": [10759],
        "anilist": "Action",
        "label": "Action",
        "name": "Action",
        "description": "High-octane thrills and intense action sequences",
    },
    "comedy": {
        "tmdb_movie": [35],
        "tmdb_tv": [35],
        "anilist": "Comedy",
        "label": "Comedy",
        "name": "Comedy",
        "description": "Laugh out loud with the funniest shows and movies",
    },
    "drama": {
        "tmdb_movie": [18],
        "tmdb_tv": [18],
        "anilist": "Drama",
        "label": "Drama",
        "name": "Drama",
        "description": "Compelling stories and emotional narratives",
    },
    "scifi": {
        "tmdb_movie": [878],
        "tmdb_tv": [10765],
        "anilist": "Sci-Fi",
        "label": "Sci-Fi",
        "name": "Sci-Fi & Fantasy",
        "description": "Explore futuristic worlds and magical realms",
    },
    "horror": {
        "tmdb_movie": [27],
        "tmdb_tv": [9648, 80],
        "anilist": "Horror",
        "label": "Horror",
        "name": "Horror & Thriller",
        "description": "Spine-chilling scares and suspenseful thrillers",
    },
    "romance": {
        "tmdb_movie": [10749],
        "tmdb_tv": [10749],
        "anilist": "Romance",
        "label": "Romance",
        "name": "Romance",
        "description": "Heartwarming love stories and romantic dramas",
    },
}


@router.get("/genres")
async def list_genres(current_user: User = Depends(get_current_user)) -> List[Dict[str, str]]:
    """The genres Discover offers, in display order, with the label and page text of each."""
    return [
        {"key": key, "label": info["label"], "name": info["name"], "description": info["description"]}
        for key, info in GENRES.items()
    ]


@router.get("/genre")
async def get_by_genre(
    genre: str,
    page: int = 1,
    sort_by: str = "popularity",
    media_type: str = "all",
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Get content by genre from TMDB and Anilist with pagination and sorting
    """
    sort_mapping = {
        "popularity": "popularity.desc",
        "rating": "vote_average.desc",
        "release_date": "release_date.desc",
        "title": "title.asc",
    }

    try:
        all_results = []
        genre_info = GENRES.get(genre.lower())

        if not genre_info:
            return {"results": []}

        movie_genre_ids = genre_info["tmdb_movie"]
        tv_genre_ids = genre_info["tmdb_tv"]
        anilist_genre = genre_info["anilist"]
        tmdb_sort = sort_mapping.get(sort_by, "popularity.desc")

        if media_type in ["all", "movie"]:
            movie_data = await tmdb_service.discover_movies(genres=movie_genre_ids, page=page, sort_by=tmdb_sort)
            for movie in movie_data.get("results", []):
                all_results.append(
                    {
                        "id": movie.get("id"),
                        "title": movie.get("title"),
                        "name": movie.get("title"),
                        "poster_path": movie.get("poster_path"),
                        "backdrop_path": movie.get("backdrop_path"),
                        "vote_average": movie.get("vote_average", 0),
                        "release_date": movie.get("release_date"),
                        "media_type": "movie",
                    }
                )

        if media_type in ["all", "show", "tv"]:
            tv_data = await tmdb_service.discover_tv(genres=tv_genre_ids, page=page, sort_by=tmdb_sort)
            for show in tv_data.get("results", []):
                all_results.append(
                    {
                        "id": show.get("id"),
                        "title": show.get("name"),
                        "name": show.get("name"),
                        "poster_path": show.get("poster_path"),
                        "backdrop_path": show.get("backdrop_path"),
                        "vote_average": show.get("vote_average", 0),
                        "first_air_date": show.get("first_air_date"),
                        "media_type": "show",
                    }
                )

        if media_type in ["all", "anime"]:
            anime_results = await anilist_service.get_by_genre(anilist_genre, page=page, per_page=20)
            for anime in anime_results:
                title = anime.get("title", {})
                anime_title = title.get("english") or title.get("romaji")

                start_date = anilist_service._parse_anilist_date(anime.get("startDate"))
                release_date_str = start_date.strftime("%Y-%m-%d") if start_date else None

                all_results.append(
                    {
                        "id": anime.get("id"),
                        "title": anime_title,
                        "name": anime_title,
                        "poster_path": anime.get("coverImage", {}).get("large"),
                        "backdrop_path": anime.get("bannerImage"),
                        "vote_average": anime.get("averageScore") / 10 if anime.get("averageScore") else 0,
                        "release_date": release_date_str,
                        "media_type": "anime",
                        "anilist_id": anime.get("id"),
                    }
                )

        if sort_by == "popularity":
            all_results.sort(key=lambda x: x.get("vote_average", 0) * (x.get("vote_count", 1) or 1), reverse=True)
        elif sort_by == "rating":
            all_results.sort(key=lambda x: x.get("vote_average", 0), reverse=True)
        elif sort_by == "release_date":
            all_results.sort(key=lambda x: x.get("release_date") or x.get("first_air_date") or "", reverse=True)
        elif sort_by == "title":
            all_results.sort(key=lambda x: x.get("title", "").lower())

        return {"results": all_results[:20]}
    except Exception as e:
        print(f"Error fetching genre content: {e}")
        return {"results": []}


@router.get("/music/charts")
async def get_music_charts(
    limit: int = 50,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Get global music charts from Deezer (top tracks, albums, artists)
    """
    try:
        charts = await deezer_service.get_chart(limit)

        return {
            "tracks": charts.get("tracks", {}).get("data", []),
            "albums": charts.get("albums", {}).get("data", []),
            "artists": charts.get("artists", {}).get("data", []),
        }
    except Exception as e:
        print(f"Error fetching music charts: {e}")
        return {"tracks": [], "albums": [], "artists": []}


@router.get("/music/genres")
async def get_music_genres(
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Get all available music genres from Deezer
    """
    try:
        genres = await deezer_service.get_genres()
        return {"results": genres}
    except Exception as e:
        print(f"Error fetching music genres: {e}")
        return {"results": []}


@router.get("/music/genre/{genre_id}")
async def get_music_by_genre(
    genre_id: int,
    limit: int = 50,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Get top artists for a specific music genre
    """
    try:
        artists = await deezer_service.get_genre_artists(genre_id, limit)

        formatted_results = []
        for artist in artists:
            formatted_results.append(
                {
                    "id": artist.get("id"),
                    "name": artist.get("name"),
                    "picture": artist.get("picture_medium"),
                    "picture_xl": artist.get("picture_xl"),
                    "nb_album": artist.get("nb_album"),
                    "nb_fan": artist.get("nb_fan"),
                    "media_type": "music",
                }
            )

        return {"results": formatted_results}
    except Exception as e:
        print(f"Error fetching genre artists: {e}")
        return {"results": []}
