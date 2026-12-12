"""
Naming token engine.

Renders the Radarr/Sonarr-style naming presets stored in media_profiles
(*_naming_format / *_folder_format) into real file and folder names. The frontend
presets use tokens like {Movie CleanTitle}, {Release Year}, {TmdbId},
{MediaInfo AudioCodec}, {-Release Group}, and Radarr optional-group syntax such as
{[Quality Full]}. This module resolves those tokens from database rows plus ffprobe
media info and the release filename, then cleans up empty groups and separators.

The presets themselves are never modified.
"""

import asyncio
import re
from typing import Any, Callable, Dict, Iterable, List, Optional

from app.services import music_quality, release_vocab
from app.services.metadata_extractor import metadata_extractor
from app.services.filename_parser import FilenameParser

_filename_parser = FilenameParser()

# Tokens every video type shares, as (name, description).
_VIDEO_QUALITY_TOKENS = (
    ("Quality Full", "Source and resolution"),
    ("Quality Title", "Source and resolution, space separated"),
    ("Quality Source", "Source type"),
    ("Quality Resolution", "Resolution"),
    ("MediaInfo VideoCodec", "Video codec"),
    ("MediaInfo VideoBitDepth", "Bit depth"),
    ("MediaInfo VideoDynamicRangeType", "HDR type, empty for SDR"),
    ("MediaInfo AudioCodec", "Audio codec"),
    ("MediaInfo AudioChannels", "Audio channels"),
    ("MediaInfo AudioLanguages", "Audio languages"),
    ("MediaInfo SubtitleLanguages", "Subtitle languages"),
    ("Release Group", "Release group name"),
)

# Every token a format can use per media type, in the order the profile editor offers
# them, as (token text, description). The token text is what goes inside the braces. A
# :00 suffix pads a number to that many digits. The renderer resolves exactly these names.
NAMING_TOKENS = {
    "movie": (
        ("Movie Title", "Movie title"),
        ("Movie CleanTitle", "Movie title, the form the default layouts use"),
        ("Movie TitleThe", "Title with a leading article moved to the end"),
        ("Release Year", "Movie release year"),
        ("TmdbId", "TMDB database ID"),
        ("ImdbId", "IMDB database ID"),
        ("Edition Tags", "Edition info"),
        *_VIDEO_QUALITY_TOKENS,
    ),
    "show": (
        ("Show Title", "Show title"),
        ("Show CleanTitle", "Show title, the form the default layouts use"),
        ("Show TitleThe", "Title with a leading article moved to the end"),
        ("Release Year", "Show release year"),
        ("TvdbId", "TVDB database ID"),
        ("TmdbId", "TMDB database ID"),
        ("ImdbId", "IMDB database ID"),
        ("Season", "Season number"),
        ("Season:00", "Season number (2 digits)"),
        ("Episode", "Episode number"),
        ("Episode:00", "Episode number (2 digits)"),
        ("Episode Title", "Episode title"),
        ("Absolute Episode", "Absolute episode number"),
        ("Air Date", "Episode air date"),
        *_VIDEO_QUALITY_TOKENS,
    ),
    "anime": (
        ("Anime Title", "Anime title"),
        ("Anime CleanTitle", "Anime title, the form the default layouts use"),
        ("Release Year", "Release year"),
        ("TmdbId", "TMDB database ID"),
        ("AnilistId", "AniList database ID"),
        ("MalId", "MyAnimeList database ID"),
        ("Season", "Season number"),
        ("Season:00", "Season number (2 digits)"),
        ("Episode", "Episode number"),
        ("Episode:00", "Episode number (2 digits)"),
        ("Absolute Episode", "Absolute episode number"),
        ("Episode Title", "Episode title"),
        ("Edition Tags", "Edition info"),
        *_VIDEO_QUALITY_TOKENS,
    ),
    "music": (
        ("artist", "Artist name"),
        ("albumartist", "Album artist"),
        ("album", "Album name"),
        ("year", "Release year"),
        ("track", "Track number"),
        ("track:00", "Track number (2 digits)"),
        ("disc", "Disc number"),
        ("disc:00", "Disc number (2 digits)"),
        ("title", "Track title"),
        ("genre", "Genre"),
        ("format", "Audio format"),
        ("bitrate", "Audio bitrate in kbps"),
        ("quality", "Quality group of the file, such as Lossless"),
    ),
}

# The inside of one {...} group. Decoration such as [ ] ( ) - and spaces may surround the
# token name, and :00 pads it. The name must then equal a known token exactly.
_GROUP = re.compile(
    r"^(?P<prefix>[^A-Za-z0-9]*)(?P<name>[A-Za-z0-9][A-Za-z0-9 ]*?)(?::(?P<pad>0+))?(?P<suffix>[^A-Za-z0-9]*)$"
)


def _tokenName(tokenText: str) -> str:
    return tokenText.split(":", 1)[0]


KNOWN_TOKENS = frozenset(_tokenName(text) for tokens in NAMING_TOKENS.values() for text, _ in tokens)

# Naming a new profile starts with, and the value used when a profile leaves a field unset,
# by profile column. These are Jellyfin's recommended layouts. Shows and anime keep each
# season in its own Season folder inside the series folder.
_MOVIE_FILE = (
    "{Movie CleanTitle} ({Release Year}) [tmdbid-{TmdbId}] - {Edition Tags} {[Quality Full]}"
    "{[MediaInfo AudioCodec} {MediaInfo AudioChannels]}{[MediaInfo VideoDynamicRangeType]}"
    "{[MediaInfo VideoCodec]}{-Release Group}"
)
_ANIME_FILE = (
    "{Anime Title} - S{Season:00}E{Episode:00} - {Episode Title} {[Quality Full]}"
    "{[MediaInfo AudioCodec} {MediaInfo AudioChannels]}{[MediaInfo AudioLanguages]}"
    "[{MediaInfo VideoCodec} {MediaInfo VideoBitDepth}bit]{-Release Group}"
)
NAMING_DEFAULTS = {
    "movie_folder_format": "{Movie CleanTitle} ({Release Year}) [tmdbid-{TmdbId}]",
    "movie_naming_format": _MOVIE_FILE,
    "show_folder_format": "{Show Title} ({Release Year}) [tvdbid-{TvdbId}]/Season {Season:00}",
    "show_naming_format": "{Show Title} - S{Season:00}E{Episode:00} - {Episode Title}",
    "anime_folder_format": "{Anime Title} ({Release Year}) [anilistid-{AnilistId}]/Season {Season:00}",
    "anime_naming_format": _ANIME_FILE,
    "music_artist_folder_format": "{artist}",
    "music_album_folder_format": "{album} ({year})",
    "music_track_naming_format": "{track:00} - {title}",
    "music_multi_disc_format": "{disc:00}-{track:00} - {title}",
    "illegal_char_replacement": "_",
    "colon_replacement": " -",
}

# Layouts offered as one-click presets in the profile editor, the defaults first.
NAMING_PRESETS = {
    "movie": [
        {
            "name": "Jellyfin Default",
            "folder": NAMING_DEFAULTS["movie_folder_format"],
            "file": NAMING_DEFAULTS["movie_naming_format"],
        },
        {
            "name": "Plex Default",
            "folder": "{Movie CleanTitle} ({Release Year})",
            "file": "{Movie CleanTitle} ({Release Year})",
        },
        {
            "name": "Detailed",
            "folder": "{Movie CleanTitle} ({Release Year}) [tmdbid-{TmdbId}]",
            "file": (
                "{Movie CleanTitle} ({Release Year}) - [{Quality Full}][{MediaInfo VideoCodec} "
                "{MediaInfo VideoBitDepth}bit][{MediaInfo AudioCodec} {MediaInfo AudioChannels}]{-Release Group}"
            ),
        },
    ],
    "show": [
        {
            "name": "Jellyfin Default",
            "folder": NAMING_DEFAULTS["show_folder_format"],
            "file": NAMING_DEFAULTS["show_naming_format"],
        },
        {
            "name": "Plex Default",
            "folder": "{Show Title} ({Release Year})/Season {Season:00}",
            "file": "{Show Title} - S{Season:00}E{Episode:00} - {Episode Title}",
        },
        {
            "name": "Detailed",
            "folder": "{Show Title} ({Release Year}) [tvdbid-{TvdbId}]/Season {Season:00}",
            "file": (
                "{Show Title} - S{Season:00}E{Episode:00} - {Episode Title} "
                "[{Quality Full}][{MediaInfo VideoCodec}]{-Release Group}"
            ),
        },
    ],
    "anime": [
        {
            "name": "Jellyfin Default",
            "folder": NAMING_DEFAULTS["anime_folder_format"],
            "file": NAMING_DEFAULTS["anime_naming_format"],
        },
        {
            "name": "Simple",
            "folder": "{Anime Title} ({Release Year})/Season {Season:00}",
            "file": "{Anime Title} - S{Season:00}E{Episode:00} - {Episode Title}",
        },
        # Absolute numbering counts episodes across the whole series, so they share one folder.
        {
            "name": "Absolute Numbering",
            "folder": "{Anime Title} ({Release Year}) [anilistid-{AnilistId}]",
            "file": (
                "{Anime Title} - {Absolute Episode} - {Episode Title} [{Quality Resolution}]"
                "[{MediaInfo VideoCodec} {MediaInfo VideoBitDepth}bit]{-Release Group}"
            ),
        },
        {
            "name": "Detailed (10bit)",
            "folder": "{Anime Title} ({Release Year}) [anilistid-{AnilistId}]/Season {Season:00}",
            "file": (
                "{Anime Title} ({Release Year}) - S{Season:00}E{Episode:00} - [{Quality Full}][{MediaInfo VideoCodec} "
                "{MediaInfo VideoBitDepth}bit][{MediaInfo AudioCodec} {MediaInfo AudioChannels}]"
                "[{MediaInfo AudioLanguages}]{-Release Group}"
            ),
        },
    ],
    "music": {
        "artist": [
            {"name": "Simple", "format": NAMING_DEFAULTS["music_artist_folder_format"]},
            {"name": "With Genre", "format": "{genre}/{artist}"},
        ],
        "album": [
            {"name": "Name (Year)", "format": NAMING_DEFAULTS["music_album_folder_format"]},
            {"name": "Year - Name", "format": "{year} - {album}"},
            {"name": "Name Only", "format": "{album}"},
        ],
        "track": [
            {"name": "Number - Title", "format": NAMING_DEFAULTS["music_track_naming_format"]},
            {"name": "Title Only", "format": "{title}"},
            {"name": "Artist - Title", "format": "{artist} - {title}"},
        ],
        "multiDisc": [
            {"name": "Disc-Track - Title", "format": NAMING_DEFAULTS["music_multi_disc_format"]},
            {"name": "Disc.Track - Title", "format": "{disc}.{track:00} - {title}"},
            {"name": "Track Only", "format": "{track:00} - {title}"},
        ],
    },
}


def namingFormat(profile: Any, column: str) -> str:
    """
    A profile's naming value for a column, or the default when the profile has none. A
    format left empty takes the default, while an empty replacement character is kept, since
    it means illegal characters are removed.
    """
    if profile is None:
        value = None
    elif hasattr(profile, "get"):
        value = profile.get(column)
    else:
        value = getattr(profile, column, None)
    if column.endswith("_format"):
        return value or NAMING_DEFAULTS[column]
    return NAMING_DEFAULTS[column] if value is None else value


def build_media_info(file_path: Optional[str]) -> Dict[str, str]:
    """Resolve the {MediaInfo ...} and {Quality Resolution} tokens from ffprobe."""
    info = {
        "Quality Resolution": "",
        "MediaInfo VideoCodec": "",
        "MediaInfo VideoBitDepth": "",
        "MediaInfo VideoDynamicRangeType": "",
        "MediaInfo AudioCodec": "",
        "MediaInfo AudioChannels": "",
        "MediaInfo AudioLanguages": "",
        "MediaInfo SubtitleLanguages": "",
    }
    if not file_path:
        return info
    meta = metadata_extractor.extract_metadata(file_path)
    if not meta:
        return info

    video = meta.get("video") or {}
    info["Quality Resolution"] = meta.get("quality") or ""
    info["MediaInfo VideoCodec"] = release_vocab.videoCodecWord(video.get("codec"))
    if video.get("bit_depth"):
        info["MediaInfo VideoBitDepth"] = str(video["bit_depth"])
    dynamic_range = video.get("dynamic_range")
    # SDR is the absence of HDR, so it is not printed in names.
    info["MediaInfo VideoDynamicRangeType"] = "" if dynamic_range in (None, "SDR") else dynamic_range

    audio_list = meta.get("audio") or []
    if audio_list:
        first = audio_list[0]
        info["MediaInfo AudioCodec"] = release_vocab.audioCodecWord(first.get("codec"))
        info["MediaInfo AudioChannels"] = release_vocab.channelLayout(first.get("channels"))
    info["MediaInfo AudioLanguages"] = _languages(audio_list, "+")
    info["MediaInfo SubtitleLanguages"] = _languages(meta.get("subtitles") or [], " ")
    return info


def _languages(streams: Iterable[Dict[str, Any]], separator: str) -> str:
    """Upper case stream languages in stream order, each once, with undetermined ones left out."""
    seen: List[str] = []
    for stream in streams:
        language = (stream.get("language") or "").upper()
        if language and language != "UND" and language not in seen:
            seen.append(language)
    return separator.join(seen)


def _titleThe(title: str) -> str:
    """A title with a leading English article moved to the end, such as Dark Knight, The."""
    match = re.match(r"^(The|A|An)\s+(.+)$", title or "")
    return f"{match.group(2)}, {match.group(1)}" if match else (title or "")


def _quality_tokens(context: Dict[str, str], release_name: Optional[str]) -> Dict[str, str]:
    """The {Quality ...} source tokens and the edition and group read from the release name."""
    parsed = release_vocab.parseVideoTitle(release_name or "")
    source = release_vocab.sourceLabel(parsed["source"])
    resolution = context.get("Quality Resolution") or ""
    return {
        "Quality Source": source,
        "Quality Full": "-".join(part for part in (source, resolution) if part),
        "Quality Title": " ".join(part for part in (source, resolution) if part),
        "Edition Tags": parsed["edition"] or "",
        "Release Group": release_vocab.releaseGroup(release_name or "") or "",
    }


def _year(value: Any) -> str:
    if not value:
        return ""
    return str(value.year) if hasattr(value, "year") else str(value)[:4]


def build_movie_context(row: Dict[str, Any], file_path: Optional[str], release_name: Optional[str]) -> Dict[str, str]:
    title = row.get("title") or ""
    ctx = build_media_info(file_path)
    ctx.update(_quality_tokens(ctx, release_name))
    ctx.update(
        {
            "Movie Title": title,
            "Movie CleanTitle": title,
            "Movie TitleThe": _titleThe(title),
            "Release Year": _year(row.get("release_date")),
            "TmdbId": str(row["tmdb_id"]) if row.get("tmdb_id") else "",
            "ImdbId": str(row["imdb_id"]) if row.get("imdb_id") else "",
        }
    )
    return ctx


def build_show_context(
    row: Dict[str, Any], episode_info: Dict[str, Any], file_path: Optional[str], release_name: Optional[str]
) -> Dict[str, str]:
    title = row.get("title") or ""
    ctx = build_media_info(file_path)
    ctx.update(_quality_tokens(ctx, release_name))
    ctx.update(
        {
            "Show Title": title,
            "Show CleanTitle": title,
            "Show TitleThe": _titleThe(title),
            "Release Year": _year(row.get("first_air_date") or row.get("release_date")),
            "TmdbId": str(row["tmdb_id"]) if row.get("tmdb_id") else "",
            "TvdbId": str(row["tvdb_id"]) if row.get("tvdb_id") else "",
            "ImdbId": str(row["imdb_id"]) if row.get("imdb_id") else "",
            "Season": _seasonToken(episode_info.get("season_number")),
            "Episode": str(episode_info.get("episode_number") or ""),
            LAST_EPISODE: _lastEpisode(episode_info),
            "Absolute Episode": str(episode_info.get("absolute_episode") or ""),
            "Episode Title": episode_info.get("episode_title") or "",
            "Air Date": episode_info.get("air_date") or "",
        }
    )
    return ctx


# Context key for the last episode a multi-episode file covers. It is no format token, so
# it only extends the Episode token into a range such as S04E15-E16.
LAST_EPISODE = "_lastEpisode"


def _lastEpisode(episodeInfo: Dict[str, Any]) -> str:
    """The last of episode_numbers when a file covers more than one episode, otherwise empty."""
    numbers = [int(n) for n in episodeInfo.get("episode_numbers") or () if n is not None]
    first = episodeInfo.get("episode_number")
    if len(numbers) < 2 or first is None or max(numbers) <= int(first):
        return ""
    return str(max(numbers))


def _seasonToken(seasonNumber: Any) -> str:
    """The Season token. Season 0, a show's specials, renders as 0 so files are named S00Exx."""
    return "" if seasonNumber is None or seasonNumber == "" else str(seasonNumber)


async def buildContext(builder: Callable[..., Dict[str, str]], *args: Any) -> Dict[str, str]:
    """
    Run build_movie_context, build_show_context or build_anime_context in a worker thread.
    Each one reads the file with ffprobe, which would otherwise block the event loop.
    """
    return await asyncio.to_thread(builder, *args)


async def episodeAirDate(conn, showId: int, seasonNumber: Any, episodeNumber: Any) -> str:
    """The air date of a show episode as YYYY-MM-DD, or empty when the episode or its date is unknown."""
    if showId is None or seasonNumber is None or episodeNumber is None:
        return ""
    airDate = await conn.fetchval(
        "SELECT air_date FROM episodes WHERE show_id = $1 AND season_number = $2 AND episode_number = $3",
        showId,
        int(seasonNumber),
        int(episodeNumber),
    )
    return airDate.isoformat() if airDate else ""


async def episodeTitle(conn, showId: int, seasonNumber: Any, episodeNumber: Any) -> str:
    """
    The title of a show episode as its row holds it, or empty when the episode or its title is
    unknown. File names take the title from here, so an import, a download and a rename agree.
    """
    if showId is None or seasonNumber is None or episodeNumber is None:
        return ""
    title = await conn.fetchval(
        "SELECT title FROM episodes WHERE show_id = $1 AND season_number = $2 AND episode_number = $3",
        showId,
        int(seasonNumber),
        int(episodeNumber),
    )
    return title or ""


def build_anime_context(
    row: Dict[str, Any], episode_info: Dict[str, Any], file_path: Optional[str], release_name: Optional[str]
) -> Dict[str, str]:
    title = row.get("title") or ""
    ctx = build_media_info(file_path)
    ctx.update(_quality_tokens(ctx, release_name))
    ctx.update(
        {
            "Anime Title": title,
            "Anime CleanTitle": title,
            "Release Year": str(row["season_year"]) if row.get("season_year") else "",
            "TmdbId": str(row["tmdb_id"]) if row.get("tmdb_id") else "",
            "AnilistId": str(row["anilist_id"]) if row.get("anilist_id") else "",
            "MalId": str(row["mal_id"]) if row.get("mal_id") else "",
            "Season": _seasonToken(episode_info.get("season_number")),
            "Episode": str(episode_info.get("episode_number") or ""),
            LAST_EPISODE: _lastEpisode(episode_info),
            "Absolute Episode": str(episode_info.get("absolute_episode") or ""),
            "Episode Title": episode_info.get("episode_title") or "",
        }
    )
    return ctx


# Music tokens read from the audio file, so a caller can skip the probe when no format uses them.
MUSIC_AUDIO_TOKENS = ("format", "bitrate", "quality")


def usesTokens(formats: Iterable[Optional[str]], names: Iterable[str]) -> bool:
    """Whether any of the formats contains one of the named tokens."""
    wanted = set(names)
    return any(_parseGroup(inner)[1] in wanted for fmt in formats for inner in re.findall(r"\{([^{}]*)\}", fmt or ""))


def build_music_context(
    *,
    artist: Optional[str],
    album: Optional[str],
    year: Any,
    track: Any,
    disc: Any,
    title: Optional[str],
    genre: Optional[str],
    audio: Optional[Dict[str, Any]] = None,
    file_path: Optional[str] = None,
) -> Dict[str, str]:
    """
    Resolve the music tokens for one track. audio is the file's first ffprobe audio stream.
    When it is not given and file_path is, the file is probed for it.
    """
    if audio is None and file_path:
        streams = (metadata_extractor.extract_metadata(file_path) or {}).get("audio") or []
        audio = streams[0] if streams else None
    tier = music_quality.tier_from_audio_info(audio) if audio else None
    bitRate = (audio or {}).get("bit_rate")
    return {
        "artist": artist or "",
        "albumartist": artist or "",
        "album": album or "",
        "year": str(year) if year else "",
        "track": str(track) if track else "",
        "disc": str(disc) if disc else "",
        "title": title or "",
        "genre": genre or "",
        "format": ((audio or {}).get("codec") or "").upper(),
        "bitrate": str(int(bitRate) // 1000) if bitRate else "",
        "quality": music_quality.group(tier) if tier else "",
    }


def _parseGroup(inner: str):
    """Split a group's inside into (prefix, token name, pad width, suffix), with name None when no known token fits."""
    match = _GROUP.match(inner)
    if not match or match.group("name") not in KNOWN_TOKENS:
        return None, None, None, None
    pad = match.group("pad")
    return match.group("prefix"), match.group("name"), len(pad) if pad else None, match.group("suffix")


def _resolve_group(inner: str, context: Dict[str, str], illegal_replacement: str, marker: str = "") -> str:
    """
    Resolve one {...} group. The inner text may carry literal decoration around the
    token name (e.g. '[Quality Full]', '-Release Group', 'Season:00'). If the token has
    a value the decoration is kept. An empty or unknown token renders the whole group
    empty, so stray {tokens} never reach disk. A slash inside a value would start a new
    folder, so it is replaced like any other illegal character. For a file covering several
    episodes the Episode token renders the range, repeating marker, the letter written just
    before the token, so S{Season:00}E{Episode:00} gives S04E15-E16 and {Season}x{Episode:00}
    gives 4x15-16.
    """
    prefix, name, pad, suffix = _parseGroup(inner)
    if name is None:
        return ""
    value = context.get(name, "")
    if value is None or value == "":
        return ""
    text = str(value).replace("/", illegal_replacement)
    if pad is not None:
        try:
            text = str(int(text)).zfill(pad)
        except ValueError, TypeError:
            pass
    last = context.get(LAST_EPISODE) if name == "Episode" else None
    if last:
        text += f"-{marker}{last.zfill(pad) if pad else last}"
    return f"{prefix}{text}{suffix}"


def _cleanup(name: str) -> str:
    """Remove empty decorations and collapse separators left by absent tokens."""
    # empty id brackets: [tmdbid-], [tvdbid-], [anilistid-]
    name = re.sub(r"\[[a-zA-Z]*id-\]", "", name)
    # empty brackets / parens
    name = re.sub(r"\[\s*\]", "", name)
    name = re.sub(r"\(\s*\)", "", name)
    # collapse whitespace within each path segment
    parts = []
    for seg in name.split("/"):
        seg = re.sub(r"\s{2,}", " ", seg)
        seg = re.sub(r"\s*-\s*$", "", seg)  # trailing separator dash
        seg = re.sub(r"^\s*-\s*", "", seg)  # leading separator dash
        seg = seg.replace(" .", ".").strip(" .")
        parts.append(seg)
    return "/".join(parts)


def _clean_illegal(name: str, illegal_replacement: str, colon_replacement: str) -> str:
    """Apply colon and illegal-character replacement per path segment (keep '/')."""
    out_parts = []
    for seg in name.split("/"):
        seg = seg.replace(":", colon_replacement)
        seg = re.sub(r'[\\*?"<>|]', illegal_replacement, seg)
        out_parts.append(seg.strip())
    return "/".join(out_parts)


def sample_context(media_type: str) -> Dict[str, str]:
    """Representative token values for the live naming preview and the token examples in the UI."""
    common = {
        "Quality Resolution": "1080p",
        "Quality Source": "Bluray",
        "Quality Full": "Bluray-1080p",
        "Quality Title": "Bluray 1080p",
        "MediaInfo VideoCodec": "HEVC",
        "MediaInfo VideoBitDepth": "10",
        "MediaInfo VideoDynamicRangeType": "HDR10",
        "MediaInfo AudioCodec": "DTS-HD MA",
        "MediaInfo AudioChannels": "5.1",
        "MediaInfo AudioLanguages": "EN",
        "MediaInfo SubtitleLanguages": "EN ES",
        "Release Group": "GROUP",
        "Edition Tags": "IMAX",
    }
    if media_type == "movie":
        return {
            **common,
            "Movie Title": "The Matrix",
            "Movie CleanTitle": "The Matrix",
            "Movie TitleThe": "Matrix, The",
            "Release Year": "1999",
            "TmdbId": "603",
            "ImdbId": "tt0133093",
        }
    if media_type == "show":
        return {
            **common,
            "Show Title": "Breaking Bad",
            "Show CleanTitle": "Breaking Bad",
            "Show TitleThe": "Breaking Bad",
            "Release Year": "2008",
            "TmdbId": "1396",
            "TvdbId": "81189",
            "ImdbId": "tt0903747",
            "Season": "1",
            "Episode": "5",
            "Absolute Episode": "5",
            "Episode Title": "Gray Matter",
            "Air Date": "2008-02-24",
        }
    if media_type == "anime":
        return {
            **common,
            "Anime Title": "Attack on Titan",
            "Anime CleanTitle": "Attack on Titan",
            "Release Year": "2013",
            "TmdbId": "1429",
            "AnilistId": "16498",
            "MalId": "16498",
            "Season": "1",
            "Episode": "5",
            "Episode Title": "First Battle",
            "Absolute Episode": "5",
        }
    if media_type == "music":
        return {
            "artist": "Pink Floyd",
            "albumartist": "Pink Floyd",
            "album": "The Wall",
            "year": "1979",
            "track": "5",
            "disc": "1",
            "title": "Mother",
            "genre": "Rock",
            "format": "FLAC",
            "bitrate": "920",
            "quality": music_quality.GROUP_LOSSLESS,
        }
    return {}


def tokenOptions() -> Dict[str, List[Dict[str, str]]]:
    """The tokens the profile editor offers per media type, each with its description and sample value."""
    return {
        mediaType: [
            {
                "token": "{" + text + "}",
                "description": description,
                "example": render("{" + text + "}", sample_context(mediaType)),
            }
            for text, description in tokens
        ]
        for mediaType, tokens in NAMING_TOKENS.items()
    }


def unknown_tokens(fmt: str) -> list:
    """Return token names in a format string that the engine does not recognize."""
    unknown = []
    for inner in re.findall(r"\{([^{}]*)\}", fmt or ""):
        if _parseGroup(inner)[1] is None:
            token = inner.strip("[]-: ")
            if token:
                unknown.append(token)
    return sorted(set(unknown))


def _episodeMarker(fmt: str, start: int) -> str:
    """The E or e written right before a token, repeated inside an episode range, or empty."""
    before = fmt[start - 1] if start > 0 else ""
    return before if before in ("E", "e") else ""


def render(
    fmt: str,
    context: Dict[str, str],
    *,
    illegal_replacement: str = "_",
    colon_replacement: str = " -",
    extension: str = "",
) -> str:
    """
    Render a naming/folder format string against a resolved token context.
    Pass extension (with leading dot) for file names; omit for folder names.
    """
    if not fmt:
        return ""
    rendered = re.sub(
        r"\{([^{}]*)\}",
        lambda m: _resolve_group(m.group(1), context, illegal_replacement, _episodeMarker(fmt, m.start())),
        fmt,
    )
    rendered = _cleanup(rendered)
    rendered = _clean_illegal(rendered, illegal_replacement, colon_replacement)
    rendered = rendered.strip("/ ").rstrip(".")
    if extension:
        rendered += extension
    return rendered
