from typing import List, Optional, Tuple
from datetime import datetime
import re
from bs4 import BeautifulSoup

from app.services import release_vocab
from app.services.indexers.base import BaseIndexer, TorrentRelease
from app.services.release_language import detectLanguage
from app.core.http_client import indexer_get


class NyaaIndexer(BaseIndexer):
    """
    Nyaa.si indexer for anime torrents
    Primary source for high-quality anime releases with fansubs
    """

    name = "Nyaa"
    # Only the official domain is used. Mirror domains are often run by third parties, so
    # an outage is reported rather than routed around.
    base_url = "https://nyaa.si"
    requires_cloudflare_bypass = False

    categories = {
        "anime": "1_0",  # Anime - All
        "anime_amv": "1_1",  # Anime - AMV
        "anime_english": "1_2",  # Anime - English-translated
        "anime_non_english": "1_3",  # Anime - Non-English-translated
        "anime_raw": "1_4",  # Anime - Raw
    }

    def __init__(self):
        pass

    async def search(
        self,
        query: str,
        category: Optional[str] = None,
        limit: int = 100,
    ) -> List[TorrentRelease]:
        """
        Search Nyaa for anime torrents
        """
        cat = self.categories.get(category, self.categories["anime_english"])

        params = {
            "f": "0",  # No filter
            "c": cat,
            "q": query,
        }

        torrents = []
        current_url = self.base_url
        # Errors are raised so the search engine records them against the indexer's health.
        response = await indexer_get(f"{current_url}/", params=params)
        response.raise_for_status()

        soup = BeautifulSoup(response.text, "html.parser")
        rows = soup.select("tr.default, tr.success, tr.danger")

        for row in rows[:limit]:
            try:
                torrent = self._parse_row(row, current_url)
                if torrent:
                    torrents.append(torrent)
            except Exception:
                continue

        return torrents

    async def get_rss(self, category: Optional[str] = None) -> List[TorrentRelease]:
        """
        Get recent uploads from Nyaa RSS feed
        """
        cat = self.categories.get(category, self.categories["anime_english"])

        params = {
            "page": "rss",
            "c": cat,
        }

        torrents = []
        current_url = self.base_url
        response = await indexer_get(f"{current_url}/", params=params)
        response.raise_for_status()

        soup = BeautifulSoup(response.text, "xml")
        items = soup.find_all("item")

        for item in items:
            try:
                torrent = self._parse_rss_item(item, current_url)
                if torrent:
                    torrents.append(torrent)
            except Exception:
                continue

        return torrents

    async def test_connection(self) -> bool:
        """
        Test if Nyaa is reachable
        """
        try:
            response = await indexer_get(f"{self.base_url}/", timeout=10.0)
            return response.status_code == 200
        except Exception:
            return False

    def _parse_row(self, row, base_url: str) -> Optional[TorrentRelease]:
        """
        Parse a table row from Nyaa search results
        """
        try:
            # Category column
            category_td = row.select_one("td:nth-of-type(1)")
            category = category_td.get("title", "").strip() if category_td else None

            # Title and links
            title_td = row.select_one("td:nth-of-type(2)")
            if not title_td:
                return None

            title_link = title_td.select_one("a:not(.comments)")
            if not title_link:
                return None

            title = title_link.get("title", title_link.text).strip()
            detail_url = base_url + title_link.get("href", "")

            # Torrent and magnet links
            links_td = row.select_one("td:nth-of-type(3)")
            torrent_link = links_td.select_one("a[href*='.torrent']") if links_td else None
            magnet_link = links_td.select_one("a[href^='magnet:']") if links_td else None

            torrent_url = base_url + torrent_link.get("href") if torrent_link else None
            magnet = magnet_link.get("href") if magnet_link else None

            # Extract info hash from magnet link
            info_hash = None
            if magnet:
                hash_match = re.search(r"btih:([a-fA-F0-9]{40})", magnet)
                if hash_match:
                    info_hash = hash_match.group(1).upper()

            # Size
            size_td = row.select_one("td:nth-of-type(4)")
            size_string = size_td.text.strip() if size_td else None
            size = self.parse_size(size_string) if size_string else None

            # Upload date
            date_td = row.select_one("td:nth-of-type(5)")
            upload_date = self._parse_date(date_td.text.strip()) if date_td else None

            # Seeders
            seeders_td = row.select_one("td:nth-of-type(6)")
            seeders = int(seeders_td.text.strip()) if seeders_td and seeders_td.text.strip().isdigit() else 0

            # Leechers
            leechers_td = row.select_one("td:nth-of-type(7)")
            leechers = int(leechers_td.text.strip()) if leechers_td and leechers_td.text.strip().isdigit() else 0

            # Nyaa colors rows its staff marked trusted green (success) and remakes red (danger).
            row_classes = row.get("class") or []
            badge = (
                "nyaa_trusted" if "success" in row_classes else ("nyaa_remake" if "danger" in row_classes else None)
            )

            # Parse anime-specific quality info
            fields, parsed = self._parse_anime_quality(title)

            return TorrentRelease(
                title=title,
                magnet=magnet,
                torrent_url=torrent_url,
                detail_url=detail_url,
                info_hash=info_hash,
                size=size,
                size_string=size_string,
                seeders=seeders,
                leechers=leechers,
                upload_date=upload_date,
                category=category,
                indexer=self.name,
                **fields,
                is_proper=release_vocab.isProper(title),
                is_repack=release_vocab.isRepack(title),
                uploader_badge=badge,
                origin_sites=["nyaa"],
                raw_data={
                    "detail_url": detail_url,
                    "subtitle_type": parsed.get("subtitle_type"),
                    "is_batch": parsed.get("is_batch"),
                    "audio_language": parsed.get("audio_language"),
                    "subtitle_language": parsed.get("subtitle_language"),
                },
            )

        except Exception:
            return None

    def _parse_rss_item(self, item, base_url: str) -> Optional[TorrentRelease]:
        """
        Parse an RSS item from Nyaa feed
        """
        try:
            title = item.find("title").text.strip()
            link = item.find("link").text.strip()

            # Get GUID which contains info hash
            guid = item.find("guid").text.strip()
            info_hash_match = re.search(r"/view/(\d+)", guid)

            # Size from description
            description = item.find("description").text if item.find("description") else ""
            size_match = re.search(r"(\d+\.?\d*\s*[KMGT]iB)", description)
            size_string = size_match.group(1) if size_match else None
            size = self.parse_size(size_string) if size_string else None

            # Seeders/Leechers from nyaa:seeders and nyaa:leechers tags
            seeders_tag = item.find("nyaa:seeders")
            leechers_tag = item.find("nyaa:leechers")
            seeders = int(seeders_tag.text) if seeders_tag and seeders_tag.text.isdigit() else 0
            leechers = int(leechers_tag.text) if leechers_tag and leechers_tag.text.isdigit() else 0

            # Publication date
            pub_date = item.find("pubDate")
            upload_date = self._parse_rss_date(pub_date.text) if pub_date else None

            # Nyaa's feed carries the same trusted and remake markers as its row colors.
            trusted_tag = item.find("nyaa:trusted")
            remake_tag = item.find("nyaa:remake")
            badge = None
            if trusted_tag and trusted_tag.text.strip().lower() == "yes":
                badge = "nyaa_trusted"
            elif remake_tag and remake_tag.text.strip().lower() == "yes":
                badge = "nyaa_remake"

            # Parse anime-specific quality info
            fields, parsed = self._parse_anime_quality(title)

            return TorrentRelease(
                title=title,
                magnet=None,  # RSS doesn't include magnet, need to fetch detail page
                uploader_badge=badge,
                origin_sites=["nyaa"],
                torrent_url=link,
                detail_url=link,
                info_hash=None,
                size=size,
                size_string=size_string,
                seeders=seeders,
                leechers=leechers,
                upload_date=upload_date,
                indexer=self.name,
                **fields,
                is_proper=release_vocab.isProper(title),
                is_repack=release_vocab.isRepack(title),
                raw_data={
                    "detail_url": guid,
                    "subtitle_type": parsed.get("subtitle_type"),
                    "is_batch": parsed.get("is_batch"),
                    "audio_language": parsed.get("audio_language"),
                    "subtitle_language": parsed.get("subtitle_language"),
                },
            )

        except Exception:
            return None

    def _parse_anime_quality(self, title: str) -> Tuple[dict, dict]:
        """
        Quality fields of an anime release name, and the anime details kept in raw_data:
        hardsub or softsub, dual audio, batch releases and the audio and subtitle languages.
        """
        title_upper = title.upper()
        fields = self.parse_quality(title)

        # Untagged anime keeps its original Japanese audio. A dub or an English tag names English.
        is_dub = bool(re.search(r"\bDUB\b|\bDUBBED\b|\[DUB\]", title_upper))
        audio_language = detectLanguage(title, "ja")
        if is_dub and audio_language == "ja":
            audio_language = "en"
        fields["language"] = audio_language

        # Subtitle language from bracketed tags, English unless the release is raw.
        subtitle_language = None
        if re.search(r"\[ENG\]|\(ENG\)|ENGLISH.*SUB", title_upper):
            subtitle_language = "en"
        elif re.search(r"\[ESP\]|\(ESP\)|SPANISH.*SUB", title_upper):
            subtitle_language = "es"
        elif re.search(r"\[FRE\]|\(FRE\)|FRENCH.*SUB", title_upper):
            subtitle_language = "fr"
        elif re.search(r"\[GER\]|\(GER\)|GERMAN.*SUB", title_upper):
            subtitle_language = "de"
        elif re.search(r"\[CHI\]|\(CHI\)|CHINESE.*SUB", title_upper):
            subtitle_language = "zh"
        elif "RAW" not in title_upper:
            subtitle_language = "en"

        # Subtitle type. Fansubs without a marker are usually softsubs, raws have none.
        if any(x in title_upper for x in ["SOFTSUB", "SOFT SUB", "[SOFTSUBS]", "SOFT SUBS"]):
            subtitle_type = "softsub"
        elif any(x in title_upper for x in ["HARDSUB", "HARD SUB", "[HARDSUBS]", "HARD SUBS"]):
            subtitle_type = "hardsub"
        elif any(x in title_upper for x in ["DUAL AUDIO", "DUAL-AUDIO", "DUALAUD", "DUAL.AUDIO"]):
            subtitle_type = "dual_audio"
            is_dub = True
        elif re.search(r"\bRAW\b", title_upper):
            subtitle_type = "raw"
        else:
            subtitle_type = "softsub"

        details = {
            "subtitle_type": subtitle_type,
            "is_batch": bool(re.search(r"BATCH|COMPLETE|\d+-\d+|\d+~\d+|SEASON", title_upper)),
            "is_dub": is_dub,
            "is_sub": subtitle_type != "raw",
            "audio_language": audio_language,
            "subtitle_language": subtitle_language,
        }
        return fields, details

    def _parse_date(self, date_str: str) -> Optional[datetime]:
        """
        Parse Nyaa date format (e.g., "2024-01-15 12:30")
        """
        try:
            return datetime.strptime(date_str, "%Y-%m-%d %H:%M")
        except Exception:
            return None

    def _parse_rss_date(self, date_str: str) -> Optional[datetime]:
        """
        Parse RSS pubDate format
        """
        try:
            from email.utils import parsedate_to_datetime

            return parsedate_to_datetime(date_str)
        except Exception:
            return None
