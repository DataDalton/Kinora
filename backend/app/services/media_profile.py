from typing import List, Optional
from dataclasses import dataclass, fields as dataclass_fields
import logging
import re
import math
from functools import lru_cache

from app.services import file_types, media_types, music_quality, release_trust, release_vocab, repacks
from app.services.indexers.base import TorrentRelease
from app.services.release_language import MULTI_LANGUAGE, detectLanguage, languageAllowed
from app.core.clock import utcNow

logger = logging.getLogger(__name__)


@lru_cache(maxsize=4096)
def _parsedTitle(title: str) -> dict:
    """Quality fields of a release name, cached since one search scores each name several times."""
    return release_vocab.parseVideoTitle(title)


# Language priority points. The first profile language earns the maximum, each later
# position earns one step less, and no listed language drops below the floor.
LANGUAGE_SCORE_MAX = 30
LANGUAGE_SCORE_STEP = 10
LANGUAGE_SCORE_FLOOR = 5

# Weighted sort shares for seeders, size and recency in a new profile, in percent.
DEFAULT_SORT_WEIGHTS = {"seeder_weight": 40, "size_weight": 40, "recency_weight": 20}


def _choice(value: str, label: str, description: str, example: Optional[str] = None) -> dict:
    entry = {"value": value, "label": label, "description": description}
    if example is not None:
        entry["example"] = example
    return entry


_REPACK_CHOICES = {
    "download": _choice(
        "download",
        "Download Fixed Versions",
        "When the group that made a file releases a REPACK or PROPER of it at the same resolution, download it "
        "and replace the file. Works with or without Auto Upgrade",
    ),
    "prefer": _choice(
        "prefer",
        "Prefer Only",
        "Rank a REPACK or PROPER above the original when choosing a release. A file already downloaded is kept",
    ),
    "ignore": _choice("ignore", "Ignore", "Treat a REPACK or PROPER like any other release"),
}

# The values each single choice profile setting accepts, in the order the profile editor
# shows them, with the label and description it prints for each.
PROFILE_CHOICES = {
    "release_group_mode": (
        _choice(
            "prefer",
            "Prefer",
            "Releases from these groups rank higher, earlier groups first. Other groups are still allowed.",
        ),
        _choice(
            "require",
            "Require",
            "Only releases from these groups are downloaded. A release whose group cannot be read is skipped.",
        ),
    ),
    "regex_mode": (
        _choice("exclude", "Must not match", "Releases whose title matches the pattern are skipped."),
        _choice("include", "Must match", "Only releases whose title matches the pattern are kept."),
    ),
    "anime_audio_preference": (
        _choice(
            "any",
            "No preference",
            "Single and dual audio releases rank the same.",
            "Japanese audio, or Japanese and English",
        ),
        _choice(
            "prefer_dual",
            "Prefer dual audio",
            "Dual audio releases rank higher. Single audio is still downloaded when nothing else matches.",
            "Picks [Dual Audio] over Japanese only",
        ),
        _choice(
            "dual_only",
            "Dual audio only",
            "Only dual audio releases are downloaded. Fewer releases match.",
            "Skips Japanese only releases",
        ),
    ),
    "repack_policy": tuple(_REPACK_CHOICES[policy] for policy in repacks.REPACK_POLICIES),
    "upgrade_replace_policy": (
        _choice("keep_old", "Keep Old", "Keep the old file in place (no automatic deletion)"),
        _choice(
            "delete_old",
            "Delete Old",
            "Delete the previous file and its subtitles after importing the upgrade. Only files inside the "
            "item's own library folder are deleted, never anything in the download folder",
        ),
        _choice("keep_versions", "Keep Versions", "Keep every quality version in the media folder (Jellyfin-style)"),
    ),
    "search_sort_preference": (
        _choice(
            "weighted", "Best Overall", "Weighted score combining seeders, size, and recency for best overall result"
        ),
        _choice("seeders", "Highest Seeders", "Prioritize torrents with the most seeders for faster downloads"),
        _choice("size", "File Size", "Sort by file size (preferring sizes within your min/max range)"),
        _choice("date", "Most Recent", "Prioritize the most recently uploaded torrents"),
    ),
    "season_pack_preference": (
        _choice(
            "prefer", "Prefer Season Packs", "Try season packs first, fall back to individual episodes if not found"
        ),
        _choice("only", "Season Packs Only", "Only download complete season packs, reject individual episodes"),
        _choice("avoid", "Individual Episodes", "Only download individual episodes, reject season packs"),
    ),
    "validation_mode": (
        _choice("allowlist", "Allowlist", "Only allow specific file extensions per media type"),
        _choice("blocklist", "Blocklist", "Block specific file extensions, allow everything else"),
    ),
    "validation_failure_action": (
        _choice("pause_notify", "Pause & Notify", "Keep torrent paused and notify user for manual review"),
        _choice("delete", "Delete", "Automatically delete torrent and downloaded files"),
        _choice("quarantine", "Quarantine", "Move to quarantine category for later review"),
    ),
}


def choiceValues(setting: str) -> tuple:
    """The values a single choice profile setting accepts, in editor order."""
    return tuple(entry["value"] for entry in PROFILE_CHOICES[setting])


# Single value settings a new profile starts with. The profile dataclass, the create
# request and the profile editor all take their defaults from here.
PROFILE_DEFAULTS = {
    "upgrade_allowed": True,
    "upgrade_replace_policy": "keep_old",
    "repack_policy": repacks.DEFAULT_REPACK_POLICY,
    "release_group_mode": "prefer",
    "regex_mode": "exclude",
    **DEFAULT_SORT_WEIGHTS,
    "search_sort_preference": "weighted",
    "season_pack_preference": "prefer",
    "search_timeout": 30,
    "max_retries": 3,
    "max_results": 100,
    "min_seeds": 1,
    "anime_allow_hardsub": False,
    "anime_audio_preference": "any",
    "anime_audio_language": "ja",
    "anime_subtitle_language": "en",
    "music_embed_lyrics": True,
    "music_embed_artwork": True,
    "media_server": "jellyfin",
    "use_hardlinks": True,
    "import_extra_files": True,
    "safety_template": release_trust.DEFAULT_TEMPLATE_FOR_NEW_PROFILES,
    "validation_enabled": True,
    "validation_mode": "allowlist",
    "validation_failure_action": "pause_notify",
    "seed_then_cleanup": False,
}


@dataclass
class MediaProfile:
    """
    Media profile for automated release selection

    All list fields are ordered by preference (highest priority first):
    - If value is in the list: it is allowed
    - Position in list: determines preference (index 0 = most preferred)
    - If value is NOT in the list: it is rejected

    Season pack preference options:
    - "prefer": Try season packs first, fall back to individual episodes
    - "only": Only download season packs, reject individual episodes
    - "avoid": Only download individual episodes, reject season packs
    """

    id: int
    name: str
    # Per-media-type quality: Movies
    movie_resolutions: Optional[List[str]] = None
    movie_codecs: Optional[List[str]] = None
    movie_sources: Optional[List[str]] = None
    movie_audio_codecs: Optional[List[str]] = None
    movie_audio_channels: Optional[List[str]] = None
    movie_hdr_formats: Optional[List[str]] = None
    movie_editions: Optional[List[str]] = None
    movie_min_size: Optional[int] = None
    movie_max_size: Optional[int] = None
    # Per-media-type quality: TV Shows
    show_resolutions: Optional[List[str]] = None
    show_codecs: Optional[List[str]] = None
    show_sources: Optional[List[str]] = None
    show_audio_codecs: Optional[List[str]] = None
    show_audio_channels: Optional[List[str]] = None
    show_hdr_formats: Optional[List[str]] = None
    show_min_size: Optional[int] = None
    show_max_size: Optional[int] = None
    # Per-media-type quality: Anime
    anime_resolutions: Optional[List[str]] = None
    anime_codecs: Optional[List[str]] = None
    anime_sources: Optional[List[str]] = None
    anime_audio_codecs: Optional[List[str]] = None
    anime_audio_channels: Optional[List[str]] = None
    anime_hdr_formats: Optional[List[str]] = None
    anime_min_size: Optional[int] = None
    anime_max_size: Optional[int] = None
    # Per-media-type indexers
    movie_indexers: Optional[List[str]] = None
    show_indexers: Optional[List[str]] = None
    anime_indexers: Optional[List[str]] = None
    music_indexers: Optional[List[str]] = None
    # Music quality ladder. music_quality_tiers is the allowed set (see
    # app.services.music_quality for the tier keys). Upgrades stop at the highest one.
    music_quality_tiers: Optional[List[str]] = None
    # Common settings
    languages: Optional[List[str]] = None
    subtitle_languages: Optional[List[str]] = None
    upgrade_allowed: bool = PROFILE_DEFAULTS["upgrade_allowed"]
    release_groups: Optional[List[str]] = None
    release_group_mode: str = PROFILE_DEFAULTS["release_group_mode"]
    regex_filters: Optional[List[str]] = None
    regex_mode: str = PROFILE_DEFAULTS["regex_mode"]
    # Anime release rules. Subtitle and audio types are read from Nyaa titles.
    anime_allow_hardsub: bool = PROFILE_DEFAULTS["anime_allow_hardsub"]
    anime_audio_preference: str = PROFILE_DEFAULTS["anime_audio_preference"]
    anime_audio_language: str = PROFILE_DEFAULTS["anime_audio_language"]
    anime_subtitle_language: str = PROFILE_DEFAULTS["anime_subtitle_language"]
    seeder_weight: int = PROFILE_DEFAULTS["seeder_weight"]
    size_weight: int = PROFILE_DEFAULTS["size_weight"]
    recency_weight: int = PROFILE_DEFAULTS["recency_weight"]
    search_sort_preference: str = PROFILE_DEFAULTS["search_sort_preference"]
    season_pack_preference: str = PROFILE_DEFAULTS["season_pack_preference"]
    search_timeout: int = PROFILE_DEFAULTS["search_timeout"]
    max_retries: int = PROFILE_DEFAULTS["max_retries"]
    max_results: int = PROFILE_DEFAULTS["max_results"]
    min_seeds: int = PROFILE_DEFAULTS["min_seeds"]
    media_server: str = PROFILE_DEFAULTS["media_server"]
    upgrade_replace_policy: str = PROFILE_DEFAULTS["upgrade_replace_policy"]
    repack_policy: str = PROFILE_DEFAULTS["repack_policy"]
    # Torrent validation settings
    validation_enabled: bool = PROFILE_DEFAULTS["validation_enabled"]
    validation_mode: str = PROFILE_DEFAULTS["validation_mode"]
    forbidden_extensions: Optional[List[str]] = None
    validation_failure_action: str = PROFILE_DEFAULTS["validation_failure_action"]
    movie_allowed_extensions: Optional[List[str]] = None
    show_allowed_extensions: Optional[List[str]] = None
    anime_allowed_extensions: Optional[List[str]] = None
    music_allowed_extensions: Optional[List[str]] = None
    # Extra files imported from a torrent. None for never_import_extensions means the default list.
    import_extra_files: bool = PROFILE_DEFAULTS["import_extra_files"]
    never_import_extensions: Optional[List[str]] = None
    # Which releases the profile may download: trusted, balanced or open (see release_trust).
    # A row without one is read as the fallback template, the way release_trust treats it.
    safety_template: str = release_trust.FALLBACK_TEMPLATE
    # Seeding cascade overrides (None = inherit global download-client default)
    seed_ratio_limit: Optional[float] = None
    seed_time_limit: Optional[int] = None
    inactive_seed_time_limit: Optional[int] = None
    seed_then_cleanup: bool = PROFILE_DEFAULTS["seed_then_cleanup"]
    auto_recovery: Optional[bool] = None

    @classmethod
    def from_row(cls, row: dict) -> "MediaProfile":
        """
        Build a MediaProfile from a media_profiles row. Columns that are not scoring
        fields (naming formats, organizer settings, timestamps) are not dataclass fields
        and are ignored. Every dataclass field is backed by a column, so a field missing
        from the row signals real schema drift and is logged rather than silently defaulted.
        """
        field_names = {f.name for f in dataclass_fields(cls)}
        row_keys = set(row.keys())
        missing = field_names - row_keys
        if missing:
            logger.warning(
                "MediaProfile.from_row: media_profiles row is missing expected fields %s "
                "(schema drift, these will fall back to defaults)",
                sorted(missing),
            )
        return cls(**{k: v for k, v in row.items() if k in field_names})

    def get_allowed_extensions_for_type(self, media_type: str) -> List[str]:
        """
        Get allowed extensions for a specific media type.
        Only used when validation_mode is 'allowlist'.

        Args:
            media_type: One of 'movie', 'show', 'anime', 'album'

        Returns:
            List of allowed file extensions (with leading dot)
        """
        type_specific = self._typeSetting(media_type, "allowed_extensions")
        if type_specific:
            return type_specific

        # Defaults apply only when the type has no list of its own.
        return list(file_types.DEFAULT_ALLOWED.get(media_types.profilePrefix(media_type) or "", []))

    def _typeSetting(self, media_type: Optional[str], field: str):
        """A per-type setting such as show_resolutions, or None when the type has no such column."""
        column = media_types.profileColumn(media_type, field)
        return getattr(self, column, None) if column else None

    def get_resolutions_for_type(self, media_type: str) -> List[str]:
        return self._typeSetting(media_type, "resolutions") or []

    def get_codecs_for_type(self, media_type: str) -> List[str]:
        return self._typeSetting(media_type, "codecs") or []

    def get_sources_for_type(self, media_type: str) -> List[str]:
        return self._typeSetting(media_type, "sources") or []

    def get_audio_codecs_for_type(self, media_type: str) -> List[str]:
        return self._typeSetting(media_type, "audio_codecs") or []

    def get_audio_channels_for_type(self, media_type: str) -> List[str]:
        return self._typeSetting(media_type, "audio_channels") or []

    def get_hdr_formats_for_type(self, media_type: str) -> List[str]:
        return self._typeSetting(media_type, "hdr_formats") or []

    def get_editions_for_type(self, media_type: str) -> List[str]:
        """Editions exist for movies only, so other types have no column and get an empty list."""
        return self._typeSetting(media_type, "editions") or []

    def get_indexers_for_type(self, media_type: str) -> Optional[List[str]]:
        return self._typeSetting(media_type, "indexers")

    def get_size_limits_for_type(self, media_type: str) -> tuple[Optional[int], Optional[int]]:
        """
        Min and max release size in bytes for a media type. The profile stores these in
        MB (1024-based, as the profile editor enters them) and releases carry bytes, so
        the stored values are converted here for every comparison.
        """
        min_mb = self._typeSetting(media_type, "min_size")
        max_mb = self._typeSetting(media_type, "max_size")
        return (
            min_mb * 1024 * 1024 if min_mb else None,
            max_mb * 1024 * 1024 if max_mb else None,
        )


async def musicProfile(conn, profileId: Optional[int]) -> MediaProfile:
    """The profile an album is searched with, or the default music tiers for an album without one."""
    row = await conn.fetchrow("SELECT * FROM media_profiles WHERE id = $1", profileId) if profileId else None
    if row:
        return MediaProfile.from_row(dict(row))
    return MediaProfile(id=0, name="Default Music", music_quality_tiers=music_quality.DEFAULT_TIERS)


class MediaProfileService:
    """
    Service for media profile management and release scoring
    Uses comprehensive quality definitions for detailed scoring
    """

    QUALITY_HIERARCHY = release_vocab.RESOLUTION_SCORES
    CODEC_HIERARCHY = release_vocab.CODEC_SCORES
    SOURCE_HIERARCHY = release_vocab.SOURCE_SCORES
    AUDIO_HIERARCHY = release_vocab.AUDIO_SCORES
    HDR_HIERARCHY = release_vocab.HDR_SCORES
    EDITION_HIERARCHY = release_vocab.EDITION_SCORES

    async def get_profile(self, profile_id: int, conn=None) -> Optional[MediaProfile]:
        """
        Load a media profile by id and build a MediaProfile.
        Acquires a pooled connection when one is not provided.
        Returns None when no profile with that id exists.
        """
        query = "SELECT * FROM media_profiles WHERE id = $1"
        if conn is not None:
            row = await conn.fetchrow(query, profile_id)
        else:
            from app.db import get_pool

            pool = await get_pool()
            async with pool.acquire() as pooled_conn:
                row = await pooled_conn.fetchrow(query, profile_id)
        if not row:
            return None
        return MediaProfile.from_row(dict(row))

    def score_release(
        self,
        release: TorrentRelease,
        profile: MediaProfile,
        preferred_uploaders: Optional[List[str]] = None,
        blocked_uploaders: Optional[List[str]] = None,
        media_type: Optional[str] = None,
    ) -> float:
        """
        Score a release based on quality profile.
        Uses per-media-type settings when media_type is provided.
        Returns float score (higher is better)
        Returns -1 if release should be rejected
        """
        score = 0.0

        # Check if release meets minimum requirements
        if not self._meets_minimum_requirements(release, profile, media_type):
            return -1.0

        # Blocked uploader check
        if blocked_uploaders and release.uploader in blocked_uploaders:
            return -1.0

        # Quality score (0-100 points). The rejection reads the title, like every hard filter.
        quality_score = self._score_quality(release.quality, profile, media_type)
        if quality_score < 0:
            return -1.0

        # What mesh members agree the files really hold replaces what the title claims, for
        # scoring only. A measured value outside the profile's lists scores nothing rather
        # than rejecting the release, so mesh data never acts as a filter.
        from app.services.mesh.truth import scoringView

        scored = scoringView(release, profile, media_type)
        if scored is not release:
            quality_score = max(0.0, self._score_quality(scored.quality, profile, media_type))
        score += quality_score

        # Codec score (0-30 points)
        codec_score = self._score_codec(scored.codec, profile, media_type)
        score += codec_score

        # Source score (0-30 points)
        source_score = self._score_source(release.source, profile, media_type)
        score += source_score

        # Audio score (0-20 points)
        audio_score = self._score_audio(scored.audio, profile, media_type)
        score += audio_score

        # Resolution score (0-15 points)
        resolution_score = self._score_resolution(scored, profile, media_type)
        score += resolution_score

        # Audio channels score (0-10 points)
        channels_score = self._score_audio_channels(scored, profile, media_type)
        score += channels_score

        # HDR score (0-20 points)
        hdr_score = self._score_hdr(scored, profile, media_type)
        score += hdr_score

        # Edition score (0-10 points)
        edition_score = self._score_edition(release, profile, media_type)
        score += edition_score

        # Language priority score (earlier in the profile's language list scores higher)
        score += self._score_language(scored, profile)

        # Weighted scoring based on profile preferences
        if profile.search_sort_preference == "weighted":
            # Seeders weighted (configurable weight)
            if release.seeders > 0:
                seeders_score = min(50, math.log10(release.seeders + 1) * 15)
                score += seeders_score * (profile.seeder_weight / 100.0)

            # Size weighted (configurable weight)
            size_penalty = self._score_size(self._size_per_episode(release), profile, media_type)
            score += size_penalty * (profile.size_weight / 100.0)

            # Recency weighted (configurable weight)
            recency_score = self._score_recency(release)
            score += recency_score * (profile.recency_weight / 100.0)
        elif profile.search_sort_preference == "seeders":
            # Pure seeder sorting
            if release.seeders > 0:
                score += min(100, math.log10(release.seeders + 1) * 30)
        elif profile.search_sort_preference == "size":
            # Prefer releases closer to expected size
            size_score = self._score_size(self._size_per_episode(release), profile, media_type)
            score += size_score * 2
        elif profile.search_sort_preference == "date":
            # Pure recency sorting
            score += self._score_recency(release) * 2

        # Preferred uploader bonus (50 points)
        if preferred_uploaders and release.uploader in preferred_uploaders:
            score += 50

        # Release group bonus, larger for groups earlier in profile.release_groups
        if profile.release_groups and release.release_group:
            if any(group.lower() in release.release_group.lower() for group in profile.release_groups):
                # Position in list determines bonus (earlier = better)
                try:
                    position = next(
                        i
                        for i, group in enumerate(profile.release_groups)
                        if group.lower() in release.release_group.lower()
                    )
                    position_bonus = max(0, 30 - (position * 5))
                    score += position_bonus
                except StopIteration:
                    pass

        # Dual audio bonus for anime profiles that prefer it. Nyaa titles carry the type.
        if media_type == "anime" and profile.anime_audio_preference == "prefer_dual":
            if (release.raw_data or {}).get("subtitle_type") == "dual_audio":
                score += 50

        # A REPACK or PROPER fixes a broken release, so it ranks above the original unless
        # the profile ignores them.
        if (release.is_proper or release.is_repack) and repacks.prefersRepacks(profile):
            score += 20

        # Season pack bonus/penalty based on preference
        # Movies, albums and other single items come in no packs, so the preference leaves them alone.
        inSeasons = media_type in ("show", "anime")
        is_season_pack = inSeasons and self._is_season_pack(release.title)
        if profile.season_pack_preference == "prefer" and is_season_pack:
            score += 100  # Strong preference for season packs
        elif profile.season_pack_preference == "only" and inSeasons and not is_season_pack:
            return -1.0  # Reject individual episodes
        elif profile.season_pack_preference == "avoid" and is_season_pack:
            return -1.0  # Reject season packs

        return score

    def _meets_minimum_requirements(
        self, release: TorrentRelease, profile: MediaProfile, media_type: Optional[str] = None
    ) -> bool:
        """
        Check if release meets minimum requirements.
        Requires media_type to use per-media-type settings.
        Only values in the profile lists are allowed.
        """
        # Get per-type settings (no fallback to global)
        resolutions = profile.get_resolutions_for_type(media_type) if media_type else []
        codecs = profile.get_codecs_for_type(media_type) if media_type else []
        sources = profile.get_sources_for_type(media_type) if media_type else []
        audio_codecs = profile.get_audio_codecs_for_type(media_type) if media_type else []
        audio_channels = profile.get_audio_channels_for_type(media_type) if media_type else []
        hdr_formats = profile.get_hdr_formats_for_type(media_type) if media_type else []
        editions = profile.get_editions_for_type(media_type) if media_type else []
        min_size, max_size = profile.get_size_limits_for_type(media_type) if media_type else (None, None)

        # Each list, when set, must accept the release value. A value the name does not
        # carry passes, since nothing says the release breaks the rule.
        checks = (
            ("quality", resolutions),
            ("codec", codecs),
            ("source", sources),
            ("audio", audio_codecs),
            ("audio_channels", audio_channels),
            ("hdr", hdr_formats),
            ("edition", editions),
        )
        for field, allowed in checks:
            value = self._field(release, field)
            if allowed and value and release_vocab.profilePosition(field, value, allowed) is None:
                return False

        # Language must be in list (if specified). Multi releases pass when the list allows several languages.
        if profile.languages:
            language = release.language or detectLanguage(release.title)
            if not languageAllowed(language, profile.languages):
                return False

        # Size constraints
        # Show and anime packs are measured per episode, matching how the limits are set.
        size = self._size_per_episode(release)
        if min_size and size and size < min_size:
            return False

        if max_size and size and size > max_size:
            return False

        # Minimum seeders threshold from profile
        minSeeds = profile.min_seeds if profile.min_seeds is not None else 1
        if release.seeders < minSeeds:
            return False

        # In require mode the release group must be in the list, compared as whole names
        # ignoring case, so "SPARKS" never matches lookalikes such as "SPARKS-fake". A release
        # whose group cannot be read does not pass. Prefer mode only affects the score.
        if profile.release_groups and profile.release_group_mode == "require":
            allowed_groups = {g.strip().lower() for g in profile.release_groups if g and g.strip()}
            if (release.release_group or "").strip().lower() not in allowed_groups:
                return False

        # Include mode keeps titles matching every pattern. Exclude mode drops titles matching any.
        patterns = [p for p in (profile.regex_filters or []) if p and p.strip()]
        if patterns:
            matches = [re.search(pattern, release.title, re.IGNORECASE) for pattern in patterns]
            if profile.regex_mode == "include" and not all(matches):
                return False
            if profile.regex_mode != "include" and any(matches):
                return False

        return True

    def _listScore(
        self,
        field: str,
        value: Optional[str],
        values: List[str],
        hierarchy: dict,
        weight: float,
        top: float,
        step: float,
    ) -> float:
        """
        Points for a value a profile list accepts. Earlier list positions earn more, from
        top down by step each, plus the value's hierarchy score times weight. A value the
        list does not accept earns nothing.
        """
        position = release_vocab.profilePosition(field, value, values)
        if position is None:
            return 0.0
        return hierarchy.get(value, 0) * weight + max(0, top - position * step)

    def _score_quality(self, quality: Optional[str], profile: MediaProfile, media_type: Optional[str] = None) -> float:
        """Resolution points from its hierarchy and list position, or -1 when the list rejects it."""
        resolutions = profile.get_resolutions_for_type(media_type) if media_type else []
        if not quality or not resolutions:
            return 0.0
        if release_vocab.profilePosition("quality", quality, resolutions) is None:
            return -1.0
        return self._listScore("quality", quality, resolutions, self.QUALITY_HIERARCHY, 25, 25, 5)

    def _score_codec(self, codec: Optional[str], profile: MediaProfile, media_type: Optional[str] = None) -> float:
        codecs = profile.get_codecs_for_type(media_type) if media_type else []
        return self._listScore("codec", codec, codecs, self.CODEC_HIERARCHY, 10, 15, 3)

    def _score_source(self, source: Optional[str], profile: MediaProfile, media_type: Optional[str] = None) -> float:
        sources = profile.get_sources_for_type(media_type) if media_type else []
        return self._listScore("source", source, sources, self.SOURCE_HIERARCHY, 5, 15, 3)

    def _score_audio(self, audio: Optional[str], profile: MediaProfile, media_type: Optional[str] = None) -> float:
        audio_codecs = profile.get_audio_codecs_for_type(media_type) if media_type else []
        return self._listScore("audio", audio, audio_codecs, self.AUDIO_HIERARCHY, 0.2, 20, 4)

    def _score_hdr(self, release: TorrentRelease, profile: MediaProfile, media_type: Optional[str] = None) -> float:
        hdr_formats = profile.get_hdr_formats_for_type(media_type) if media_type else []
        hdr = self._field(release, "hdr")
        return self._listScore("hdr", hdr, hdr_formats, self.HDR_HIERARCHY, 0.1, 20, 5)

    def _score_edition(
        self, release: TorrentRelease, profile: MediaProfile, media_type: Optional[str] = None
    ) -> float:
        editions = profile.get_editions_for_type(media_type) if media_type else []
        edition = self._field(release, "edition")
        return self._listScore("edition", edition, editions, self.EDITION_HIERARCHY, 0.1, 10, 2)

    def _score_recency(self, release: TorrentRelease) -> float:
        """
        Score a release by age from its upload_date. Newer releases score higher,
        decaying by roughly half every 30 days. Returns 0 when no date is known.
        """
        if not release.upload_date:
            return 0.0

        from datetime import timezone

        upload = release.upload_date
        if upload.tzinfo is None:
            upload = upload.replace(tzinfo=timezone.utc)

        age_days = max(0.0, (utcNow() - upload).total_seconds() / 86400.0)
        return 50.0 * math.exp(-age_days / 30.0)

    @staticmethod
    def _size_per_episode(release: TorrentRelease) -> Optional[int]:
        """Release size divided by the episodes it holds, or the whole size when that count is unknown."""
        if release.size and release.episode_count and release.episode_count > 1:
            return release.size // release.episode_count
        return release.size

    def _score_size(self, size: Optional[int], profile: MediaProfile, media_type: Optional[str] = None) -> float:
        """Penalty for size outside optimal range"""
        if not size:
            return 0.0

        min_size, max_size = profile.get_size_limits_for_type(media_type) if media_type else (None, None)
        penalty = 0.0

        # If size is way outside range, apply penalty
        if min_size and size < min_size * 0.8:
            penalty -= 20

        if max_size and size > max_size * 1.2:
            penalty -= 20

        return penalty

    def _is_season_pack(self, title: str) -> bool:
        """
        Detect if release is a season pack
        Common patterns: S01, Season 1, Complete Season, etc.
        """
        title_upper = title.upper()

        # Season pack indicators
        season_pack_patterns = [
            r"S\d{1,2}\s*COMPLETE",
            r"SEASON\s*\d{1,2}\s*COMPLETE",
            r"COMPLETE\s*SEASON",
            r"SEASON\s*\d{1,2}(?!\s*E\d{1,4})",  # S01 without E01
            r"S\d{1,2}(?!\s*E\d{1,4})",  # S01 without episode number
        ]

        import re

        for pattern in season_pack_patterns:
            if re.search(pattern, title_upper):
                # Make sure it's not a single episode (S01E01)
                if not re.search(r"S\d{1,2}E\d{1,4}", title_upper):
                    return True

        return False

    @staticmethod
    def _field(release: TorrentRelease, field: str) -> Optional[str]:
        """A quality field of a release, read from its name when the release does not carry it."""
        return getattr(release, field, None) or _parsedTitle(release.title or "")[field]

    def _score_language(self, release: TorrentRelease, profile: MediaProfile) -> float:
        """
        Score a release by where its language sits in the profile's language list.

        The first language earns the most points and each later one earns fewer. A
        multi release scores as the second choice, since the tag does not say which
        languages it carries. Returns 0 when the profile has no language list.
        """
        if not profile.languages:
            return 0.0
        language = release.language or detectLanguage(release.title)
        if language == MULTI_LANGUAGE and MULTI_LANGUAGE not in profile.languages:
            position = 1
        elif language in profile.languages:
            position = profile.languages.index(language)
        else:
            return 0.0
        return float(max(LANGUAGE_SCORE_FLOOR, LANGUAGE_SCORE_MAX - position * LANGUAGE_SCORE_STEP))

    def _score_resolution(
        self, release: TorrentRelease, profile: MediaProfile, media_type: Optional[str] = None
    ) -> float:
        resolutions = profile.get_resolutions_for_type(media_type) if media_type else []
        resolution = self._field(release, "quality")
        return self._listScore("quality", resolution, resolutions, {}, 0, 15, 3)

    def _score_audio_channels(
        self, release: TorrentRelease, profile: MediaProfile, media_type: Optional[str] = None
    ) -> float:
        audio_channels = profile.get_audio_channels_for_type(media_type) if media_type else []
        channels = self._field(release, "audio_channels")
        return self._listScore("audio_channels", channels, audio_channels, {}, 0, 10, 2)

    def select_best_release(
        self,
        releases: List[TorrentRelease],
        profile: MediaProfile,
        preferred_uploaders: Optional[List[str]] = None,
        blocked_uploaders: Optional[List[str]] = None,
        media_type: Optional[str] = None,
    ) -> Optional[TorrentRelease]:
        """
        Select the best release from a list based on quality profile.
        Uses per-media-type settings when media_type is provided.
        """
        if not releases:
            return None

        scored_releases = []

        for release in releases:
            score = self.score_release(release, profile, preferred_uploaders, blocked_uploaders, media_type)
            if score >= 0:  # Only include valid releases
                scored_releases.append((release, score))

        if not scored_releases:
            return None

        # Sort by score, highest first. Mesh confirmations, whether a member has the release
        # and download speed only order releases with the same score, so they never lift a
        # release over a better scored one.
        from app.services.mesh.convergence import rankKey

        scored_releases.sort(key=lambda x: (x[1], *rankKey(x[0])), reverse=True)

        return scored_releases[0][0]

    def needs_upgrade(
        self,
        current_quality: str,
        new_quality: str,
        profile: MediaProfile,
        media_type: Optional[str] = None,
        upgrade_allowed: Optional[bool] = None,
    ) -> bool:
        """
        Check if new release is an upgrade over current.

        upgrade_allowed is the effective per-item decision (item override, else the
        profile default). When None, the profile default is used so callers that do not
        track a per-item override keep the previous behavior. A per-item value of True
        wins over a profile whose default is False, and vice versa.
        """
        effective_allowed = profile.upgrade_allowed if upgrade_allowed is None else upgrade_allowed
        if not effective_allowed:
            return False

        current_rank = self.QUALITY_HIERARCHY.get(current_quality, 0)
        new_rank = self.QUALITY_HIERARCHY.get(new_quality, 0)

        # New quality must be higher
        if new_rank <= current_rank:
            return False

        # Check if new quality is in the allowed resolutions list
        resolutions = profile.get_resolutions_for_type(media_type) if media_type else []
        if resolutions and new_quality not in resolutions:
            return False

        return True


media_profile_service = MediaProfileService()
