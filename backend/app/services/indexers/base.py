from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field
from datetime import datetime

from app.services import release_vocab
from app.services.release_language import detectLanguage


@dataclass
class TorrentRelease:
    """
    Standardized torrent release information
    """

    title: str
    magnet: Optional[str] = None
    torrent_url: Optional[str] = None
    detail_url: Optional[str] = None  # indexer detail/page URL for the release
    info_hash: Optional[str] = None
    size: Optional[int] = None  # Size in bytes
    size_string: Optional[str] = None
    seeders: int = 0
    leechers: int = 0
    upload_date: Optional[datetime] = None
    uploader: Optional[str] = None
    category: Optional[str] = None
    indexer: str = ""
    quality: Optional[str] = None  # Parsed quality (1080p, 720p, etc.)
    codec: Optional[str] = None  # Parsed codec (x264, x265, etc.)
    source: Optional[str] = None  # Parsed source (BluRay, WEB-DL, etc.)
    audio: Optional[str] = None  # Parsed audio codec
    audio_channels: Optional[str] = None  # Parsed audio channels (7.1, 5.1, Atmos, etc.)
    hdr: Optional[str] = None  # Parsed HDR format (Dolby Vision, HDR10+, HDR10, SDR)
    edition: Optional[str] = None  # Parsed edition (IMAX, Director's Cut, etc.)
    language: Optional[str] = None  # Parsed language code
    release_group: Optional[str] = None
    # Episodes a show or anime release holds, set during selection so size limits
    # apply per episode. Not cached, since it depends on the series searched for.
    episode_count: Optional[int] = None
    is_proper: bool = False
    is_repack: bool = False
    # Music-specific fields
    audio_format: Optional[str] = None  # FLAC, MP3, AAC, OGG, etc.
    audio_bitrate: Optional[str] = None  # 320, 256, 128, V0, etc.
    bit_depth: Optional[int] = None  # Lossless bit depth parsed from title (16, 24)
    sample_rate: Optional[int] = None  # Lossless sample rate in Hz parsed from title (44100, 96000)
    quality_tier: Optional[str] = None  # Best-effort music quality tier from the title
    is_lossless: bool = False
    is_discography: bool = False
    artist: Optional[str] = None
    album: Optional[str] = None
    year: Optional[int] = None
    # Trust signals. uploader_badge is set by the indexer that shows one: ext_verified for
    # ext.to's Trusted Uploader badge, nyaa_trusted or nyaa_remake for Nyaa's row colors.
    # origin_sites lists every site the torrent is known to be listed on, such as 1337x
    # or tpb. trust_category is filled in by release_trust after duplicate copies of the
    # same torrent are merged.
    uploader_badge: Optional[str] = None
    origin_sites: List[str] = field(default_factory=list)
    trust_category: Optional[str] = None
    raw_data: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to a JSON-safe dict for caching. raw_data is dropped."""
        from dataclasses import asdict

        data = asdict(self)
        data.pop("raw_data", None)
        data.pop("episode_count", None)
        if self.upload_date is not None:
            data["upload_date"] = self.upload_date.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TorrentRelease":
        """Rebuild a TorrentRelease from a cached dict."""
        data = dict(data)
        data.pop("raw_data", None)
        data.pop("episode_count", None)
        upload_date = data.get("upload_date")
        if isinstance(upload_date, str):
            try:
                data["upload_date"] = datetime.fromisoformat(upload_date)
            except ValueError:
                data["upload_date"] = None
        return cls(**data)


class BaseIndexer(ABC):
    """
    Base class for all indexer implementations
    Ensures consistent interface across different torrent sites
    """

    name: str = ""
    base_url: str = ""
    requires_cloudflare_bypass: bool = False
    categories: Dict[str, str] = {}

    @abstractmethod
    async def search(
        self,
        query: str,
        category: Optional[str] = None,
        limit: int = 100,
    ) -> List[TorrentRelease]:
        """
        Search the indexer for torrents
        """
        pass

    @abstractmethod
    async def get_rss(self, category: Optional[str] = None) -> List[TorrentRelease]:
        """
        Get recent uploads from RSS feed
        """
        pass

    async def ensure_download_source(self, release: TorrentRelease) -> TorrentRelease:
        """
        Resolve the magnet or torrent source for a chosen release when it was not
        captured during search. Indexers whose listings already include the source
        (YTS, Nyaa) keep the default no-op. Indexers that require a detail-page fetch
        (1337x) override this so the fetch happens once, at download time, rather than
        for every search result.
        """
        return release

    @abstractmethod
    async def test_connection(self) -> bool:
        """
        Test if the indexer is reachable
        """
        pass

    # Language a release name without a language tag is assumed to carry.
    untaggedLanguage = "en"

    def parse_quality(self, title: str) -> Dict[str, Any]:
        """
        Quality fields of a video release name, read by the shared release parser, plus
        its audio language.
        """
        parsed = release_vocab.parseVideoTitle(title)
        parsed["language"] = detectLanguage(title, self.untaggedLanguage)
        return parsed

    def parse_size(self, size_str: str) -> Optional[int]:
        """
        Parse size string to bytes
        Examples: "1.5 GB", "700 MB", "4.2 GiB"
        """
        import re

        if not size_str:
            return None

        match = re.search(r"([\d.]+)\s*([KMGT])i?B", size_str, re.IGNORECASE)
        if not match:
            return None

        value = float(match.group(1))
        unit = match.group(2).upper()

        multipliers = {
            "K": 1024,
            "M": 1024**2,
            "G": 1024**3,
            "T": 1024**4,
        }

        return int(value * multipliers.get(unit, 1))

    def parse_music_quality(self, title: str) -> Dict[str, Any]:
        """
        Parse music-specific quality information from release title
        Extracts: audio format, bitrate, lossless flag, discography flag, artist, album, year
        """
        import re

        title_upper = title.upper()

        audio_format = release_vocab.musicFormat(title)
        is_lossless = release_vocab.isLosslessMusicFormat(audio_format)

        # Lossless indicators.
        if "LOSSLESS" in title_upper or "HI-RES" in title_upper or "HIRES" in title_upper:
            is_lossless = True

        # Lossless bit depth and sample rate. A combined form like "24-96" or "24/192"
        # is parsed first, then standalone bit depth and sample rate tokens.
        def _sr_hz(token):
            return {
                "44": 44100,
                "441": 44100,
                "48": 48000,
                "480": 48000,
                "88": 88200,
                "882": 88200,
                "96": 96000,
                "960": 96000,
                "176": 176400,
                "1764": 176400,
                "192": 192000,
            }.get(token.replace(".", ""))

        _sr_token = r"(44\.1|441|44|48\.0|480|48|88\.2|882|88|96\.0|960|96|176\.4|1764|176|192)"

        bit_depth = None
        sample_rate = None

        combo = re.search(r"\b(24|16)[\-/ ]" + _sr_token + r"\b", title_upper)
        if combo:
            bit_depth = int(combo.group(1))
            sample_rate = _sr_hz(combo.group(2))
            is_lossless = True

        if bit_depth is None:
            if "24BIT" in title_upper or "24-BIT" in title_upper or "24 BIT" in title_upper:
                bit_depth = 24
                is_lossless = True
            elif "16BIT" in title_upper or "16-BIT" in title_upper or "16 BIT" in title_upper:
                bit_depth = 16

        if sample_rate is None:
            sr_match = re.search(_sr_token + r"\s*K?HZ", title_upper)
            if sr_match:
                sample_rate = _sr_hz(sr_match.group(1))

        # Lossy bitrate (320, 256, 192, 128, V0, V2). Only parsed for lossy releases so a
        # lossless sample rate like "192kHz" is never read as a 192 kbps bitrate.
        audio_bitrate = None
        if not is_lossless:
            if "320" in title_upper:
                audio_bitrate = "320"
            elif "256" in title_upper:
                audio_bitrate = "256"
            elif "192" in title_upper:
                audio_bitrate = "192"
            elif "128" in title_upper:
                audio_bitrate = "128"
            elif "V0" in title_upper:
                audio_bitrate = "V0"
            elif "V2" in title_upper:
                audio_bitrate = "V2"

        # Discography detection
        is_discography = any(
            x in title_upper
            for x in [
                "DISCOGRAPHY",
                "DISCOGRAFIA",
                "COMPLETE DISCOGRAPHY",
                "FULL DISCOGRAPHY",
                "COLLECTION",
                "COMPLETE COLLECTION",
                "ANTHOLOGY",
                "COMPLETE WORKS",
            ]
        )

        # Year detection
        year = None
        year_match = re.search(r"[\[\(]?(19\d{2}|20[0-2]\d)[\]\)]?", title)
        if year_match:
            year = int(year_match.group(1))

        # Artist/Album parsing (common patterns)
        artist = None
        album = None

        # Pattern: "Artist - Album"
        artist_album_match = re.match(r"^([^-]+)\s*-\s*(.+?)(?:\s*[\[\(]|$)", title)
        if artist_album_match:
            artist = artist_album_match.group(1).strip()
            album = artist_album_match.group(2).strip()
            # Clean up album name (remove year, format indicators)
            album = re.sub(r"\s*[\[\(].*$", "", album).strip()

        release_group = release_vocab.releaseGroup(title)

        from app.services import music_quality

        quality_tier = music_quality.tier_from_fields(audio_format, audio_bitrate, is_lossless, bit_depth, sample_rate)

        return {
            "audio_format": audio_format,
            "audio_bitrate": audio_bitrate,
            "bit_depth": bit_depth,
            "sample_rate": sample_rate,
            "quality_tier": quality_tier,
            "is_lossless": is_lossless,
            "is_discography": is_discography,
            "artist": artist,
            "album": album,
            "year": year,
            "release_group": release_group,
        }
