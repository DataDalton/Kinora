"""
Signed mesh records.

Every fact an instance shares is one record. The record is a JSON object encoded in a
canonical form (sorted keys, no whitespace, UTF-8), signed with the author's Ed25519 key,
and identified by the SHA-256 digest of its canonical bytes plus the signature. Peers store
and forward the canonical text as received, so the signature always covers exactly the
bytes on the wire.

Parsing has two layers. The envelope is checked for every record:
- the record format major, the v field, is RECORD_VERSION
- the mesh id, author key, kind name, seq and timestamps are well formed
- the canonical text is within the size limit and really is canonical
- the timestamps are sane and the lifetime is within the largest any kind allows
- the signature verifies against the author key

The body is checked only for kinds this version knows. It must have every field that kind
lists, each passing its check, and the lifetime must be within the kind's own maximum. A
record of a kind added by a newer version passes on its envelope alone, so it can be stored and
relayed to members running that version, and this version never acts on it.

Fields this version does not know, in the envelope or in the body of a known kind, are allowed
and ignored. The signature covers the whole payload, so the record is stored and relayed with
them as signed, while Record.body holds only the fields the kind lists, which is all this
version acts on. A change that older versions cannot handle by ignoring fields bumps
RECORD_VERSION.

Who may author which kind is a membership question and is checked by the caller.
"""

import hashlib
import json
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.services.indexers.names import BUILTIN_INDEXERS
from app.services.mesh import addresses

# The record format major. Records of another major fail to parse.
RECORD_VERSION = 1

# Largest canonical record accepted for most kinds, in bytes. Records describe torrents, never
# carry files. Bundle kinds set their own larger limit.
MAX_RECORD_BYTES = 4096

# A record may be dated this far ahead of the receiver's clock and still be accepted.
CLOCK_SKEW_SECONDS = 300

DAY_SECONDS = 86400

_HEX_KEY = re.compile(r"^[0-9a-f]{64}$")
_HEX_HASH = re.compile(r"^[0-9a-f]{40}$|^[0-9a-f]{64}$")
_MESH_UID = re.compile(r"^[0-9a-f]{32}$")
_HOST = re.compile(r"^(\d{1,3}\.){3}\d{1,3}$|^[0-9a-f:]{2,39}$")
# Kind names, known or not. The width matches the mesh_records.kind column.
_KIND = re.compile(r"^[a-z][a-z0-9._-]{0,31}$")
_ENVELOPE_FIELDS = frozenset({"v", "mesh", "kind", "author", "seq", "created", "expires", "body"})


class RecordError(ValueError):
    """A record failed a format, size, time or signature check."""


def _isKey(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX_KEY.match(value))


def _isName(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 64 and value.isprintable()


def _isPort(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535


def _isHost(value: Any) -> bool:
    """A literal IP address that is globally routable, see addresses.isPublicHost."""
    return isinstance(value, str) and bool(_HOST.match(value)) and addresses.isPublicHost(value)


def _isBool(value: Any) -> bool:
    return isinstance(value, bool)


def _isSignature(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{128}", value))


def isInfoHash(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX_HASH.match(value))


# Largest peer count a dead torrent report may carry.
MAX_PEER_COUNT = 10_000_000

MALWARE_REASONS = ("executable", "fake")
INDEXER_STATES = ("up", "down", "blocked")


def _isCount(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_PEER_COUNT


def _isMalwareReason(value: Any) -> bool:
    return isinstance(value, str) and value in MALWARE_REASONS


def _isIndexerState(value: Any) -> bool:
    return isinstance(value, str) and value in INDEXER_STATES


def _isSite(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 50 and value.isprintable() and value == value.strip()


def _isPrintableText(limit: int) -> Callable[[Any], bool]:
    return lambda value: isinstance(value, str) and 0 < len(value) <= limit and value.isprintable()


def _isTime(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value < 2**40


# Release fact bundles. Each entry describes one torrent this instance indexed from a
# source that allows sharing, with only its hash, title, size, site name, the seeders and
# leechers the source listed, and when this instance last saw it there.
BUNDLE_MAX_BYTES = 64 * 1024
BUNDLE_MAX_ENTRIES = 500
MAX_TITLE_CHARS = 500
MAX_RELEASE_SIZE = 2**53
# A release entry may say it was seen up to this long before the bundle was written.
BUNDLE_SEEN_MAX_AGE_DAYS = 400

# Seeder bundles. Each entry carries the seeders and leechers the public trackers reported
# for one torrent, and when the scrape ran.
SEEDERS_MAX_BYTES = 64 * 1024
SEEDERS_MAX_ENTRIES = 600
SEEDERS_AT_MAX_AGE_DAYS = 7

RELEASE_ENTRY_FIELDS = {
    "hash": isInfoHash,
    "title": _isPrintableText(MAX_TITLE_CHARS),
    "size": lambda value: value is None
    or (isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_RELEASE_SIZE),
    "site": _isSite,
    "seeders": _isCount,
    "leechers": _isCount,
    "seen": _isTime,
}
SEEDER_ENTRY_FIELDS = {"hash": isInfoHash, "seeders": _isCount, "leechers": _isCount, "at": _isTime}


def _isEntryList(value: Any) -> bool:
    return isinstance(value, list) and len(value) > 0 and all(isinstance(entry, dict) for entry in value)


def _checkEntries(
    body: Dict[str, Any],
    created: int,
    fields: Dict[str, Callable[[Any], bool]],
    maxEntries: int,
    timeField: str,
    maxAgeDays: int,
) -> None:
    """
    Every entry has the allowed fields with valid values, a sane time, and a hash of its own.
    The entries are kept in the body with only those fields.
    """
    entries = body["entries"]
    if len(entries) > maxEntries:
        raise RecordError(f"bundle has more than {maxEntries} entries")
    seen = set()
    for entry in entries:
        if not all(field in entry for field in fields):
            raise RecordError("bundle entry lacks a field")
        for field, check in fields.items():
            if not check(entry[field]):
                raise RecordError(f"bundle entry field {field} is invalid")
        moment = entry[timeField]
        if moment > created + CLOCK_SKEW_SECONDS or moment < created - maxAgeDays * DAY_SECONDS:
            raise RecordError(f"bundle entry field {timeField} is out of range")
        if entry["hash"] in seen:
            raise RecordError("bundle names a torrent twice")
        seen.add(entry["hash"])
    body["entries"] = [{field: entry[field] for field in fields} for entry in entries]


def _checkReleaseBundle(body: Dict[str, Any], created: int) -> None:
    _checkEntries(body, created, RELEASE_ENTRY_FIELDS, BUNDLE_MAX_ENTRIES, "seen", BUNDLE_SEEN_MAX_AGE_DAYS)


def _checkSeederBundle(body: Dict[str, Any], created: int) -> None:
    _checkEntries(body, created, SEEDER_ENTRY_FIELDS, SEEDERS_MAX_ENTRIES, "at", SEEDERS_AT_MAX_AGE_DAYS)


# Shared work. The proactive indexing list types, the built-in RSS feeds members may split,
# and the built-in sites a search cache entry may name. Custom indexers never appear in any
# of them, so a passkey feed or a private site cannot be named.
PROACTIVE_TYPES = ("movie", "show", "anime", "artist", "album", "track")
PROACTIVE_MAX_COUNT = 1000
RSS_FEEDS = ("1337x:movies", "1337x:tv", "1337x:anime", "1337x:music", "YTS", "Nyaa")
SEARCH_SITES = BUILTIN_INDEXERS
# Largest RSS interval a member may declare, in minutes, and the most items one poll may report.
MAX_RSS_MINUTES = 1440
MAX_POLL_ITEMS = 100_000
# A poll or a search may be reported up to this long after it ran.
POLL_MAX_AGE_DAYS = 1
SEARCH_MAX_AGE_DAYS = 2
SEARCH_MAX_BYTES = 64 * 1024
SEARCH_MAX_ENTRIES = 500
_HEX_DIGEST = re.compile(r"^[0-9a-f]{64}$")


def _isProactiveCounts(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and set(PROACTIVE_TYPES) <= set(value)
        and all(
            isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= PROACTIVE_MAX_COUNT for n in value.values()
        )
    )


def _isFeedList(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) <= len(RSS_FEEDS)
        and all(isinstance(feed, str) and feed in RSS_FEEDS for feed in value)
        and len(set(value)) == len(value)
    )


def _isMinutes(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_RSS_MINUTES


def _isItemCount(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_POLL_ITEMS


def _isPollList(value: Any) -> bool:
    return isinstance(value, list) and len(value) <= len(RSS_FEEDS) and all(isinstance(v, dict) for v in value)


POLL_ENTRY_FIELDS = {
    "feed": lambda value: isinstance(value, str) and value in RSS_FEEDS,
    "at": _isTime,
    "count": _isItemCount,
}
SEARCH_ENTRY_FIELDS = {
    "key": lambda value: isinstance(value, str) and bool(_HEX_DIGEST.match(value)),
    "site": lambda value: isinstance(value, str) and value in SEARCH_SITES,
    "at": _isTime,
    "count": _isItemCount,
}


def _checkTimedEntries(
    entries: List[Dict[str, Any]],
    created: int,
    fields: Dict[str, Callable[[Any], bool]],
    maxAgeDays: int,
    identity: Callable[[Dict[str, Any]], Any],
) -> None:
    """
    Every entry has the allowed fields, an at time within range, and a subject no other entry
    has. The entries are kept with only those fields.
    """
    seen = set()
    for entry in entries:
        if not all(field in entry for field in fields):
            raise RecordError("entry lacks a field")
        for field, check in fields.items():
            if not check(entry[field]):
                raise RecordError(f"entry field {field} is invalid")
        if entry["at"] > created + CLOCK_SKEW_SECONDS or entry["at"] < created - maxAgeDays * DAY_SECONDS:
            raise RecordError("entry field at is out of range")
        subject = identity(entry)
        if subject in seen:
            raise RecordError("record names the same subject twice")
        seen.add(subject)
    entries[:] = [{field: entry[field] for field in fields} for entry in entries]


def _checkPoll(body: Dict[str, Any], created: int) -> None:
    ran = body["ran"]
    if ran > created + CLOCK_SKEW_SECONDS or ran < created - POLL_MAX_AGE_DAYS * DAY_SECONDS:
        raise RecordError("rss.poll field ran is out of range")
    _checkTimedEntries(body["feeds"], created, POLL_ENTRY_FIELDS, POLL_MAX_AGE_DAYS, lambda e: e["feed"])
    if any(entry["at"] > ran + CLOCK_SKEW_SECONDS for entry in body["feeds"]):
        raise RecordError("rss.poll names a poll after the run it reports")


def _checkSearches(body: Dict[str, Any], created: int) -> None:
    if len(body["entries"]) > SEARCH_MAX_ENTRIES:
        raise RecordError(f"search.cache has more than {SEARCH_MAX_ENTRIES} entries")
    _checkTimedEntries(
        body["entries"], created, SEARCH_ENTRY_FIELDS, SEARCH_MAX_AGE_DAYS, lambda e: (e["key"], e["site"])
    )


@dataclass(frozen=True)
class KindRule:
    fields: Dict[str, Callable[[Any], bool]]
    maxLifetimeDays: int
    # Records of this kind from one author that this instance accepts per day of arrival, across
    # all meshes, among those written in the day before they arrived. Older records, which a
    # member catching up on a mesh's history receives, have a separate budget, see
    # historyLimit.
    dailyLimit: int
    # Largest canonical record of this kind, in bytes.
    maxBytes: int = MAX_RECORD_BYTES
    # Checks across the whole body that the per-field checks cannot make, given the body and
    # the record's created time. Raises RecordError.
    bodyCheck: Optional[Callable[[Dict[str, Any], int], None]] = None
    # A lifetime cap shorter than a day, in seconds, for kinds that describe a moment.
    maxLifetimeSeconds: Optional[int] = None

    @property
    def historyLimit(self) -> int:
        """
        Records of this kind from one author written more than a day before they arrived that
        this instance accepts per day of arrival. This is the daily limit for each day of the
        kind's lifetime, up to HISTORY_DAYS. A member catching up receives that much history in
        one day of arrival, and a flood of backdated records stops there.
        """
        return self.dailyLimit * max(1, min(HISTORY_DAYS, -(-self.lifetimeSeconds // DAY_SECONDS)))

    @property
    def lifetimeSeconds(self) -> int:
        """The longest lifetime a record of this kind may have."""
        days = self.maxLifetimeDays * DAY_SECONDS
        return min(days, self.maxLifetimeSeconds) if self.maxLifetimeSeconds else days


# Days of history per kind that a member catching up receives within one day of arrival, see
# KindRule.historyLimit.
HISTORY_DAYS = 7

# Peer intros and release convergence, see app.services.mesh.peers and convergence.

# What a member currently seeds or downloads, as one snapshot split over a few parts. Each
# part lists hashes only, and a snapshot is short lived and republished while it holds.
HAVE_MAX_BYTES = 64 * 1024
HAVE_MAX_PARTS = 8
HAVE_MAX_ENTRIES = 1400
HAVE_LIFETIME_SECONDS = 2 * 3600

# A peer.serve record lives this many days and is republished well before it expires.
PEER_SERVE_LIFETIME_DAYS = 7

# The media a confirmation names, as type, id source and id, such as movie:tmdb:603.
_MEDIA_KEY = re.compile(r"^(movie|show|anime|album):(tmdb|anilist|deezer):[1-9][0-9]{0,11}$")
CONFIRM_OUTCOMES = ("imported", "failed", "wrong")
# Why a validation failed, as a category only, never a file name.
CONFIRM_REASONS = ("forbidden", "no_media", "archive")
MAX_SEASON = 1000
MAX_EPISODE = 100_000

# Bounds on a download speed fact, in bytes per second and seconds to complete.
MAX_SPEED = 2**40
MAX_DOWNLOAD_SECONDS = 400 * DAY_SECONDS


def isMediaKey(value: Any) -> bool:
    return isinstance(value, str) and bool(_MEDIA_KEY.match(value))


def _isBounded(low: int, high: int, optional: bool = False) -> Callable[[Any], bool]:
    def check(value: Any) -> bool:
        if value is None:
            return optional
        return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high

    return check


def _isHashList(value: Any) -> bool:
    return isinstance(value, list) and len(value) <= HAVE_MAX_ENTRIES and all(isInfoHash(v) for v in value)


def _checkHave(body: Dict[str, Any], created: int) -> None:
    if body["part"] >= body["parts"]:
        raise RecordError("have part is out of range")
    seeding, downloading = body["seeding"], body["downloading"]
    if len(seeding) + len(downloading) > HAVE_MAX_ENTRIES:
        raise RecordError(f"have lists more than {HAVE_MAX_ENTRIES} torrents")
    if len(set(seeding) | set(downloading)) != len(seeding) + len(downloading):
        raise RecordError("have names a torrent twice")


def _checkConfirm(body: Dict[str, Any], created: int) -> None:
    if (body["outcome"] == "failed") != (body["reason"] is not None):
        raise RecordError("release.confirm carries a reason only for a failed validation")
    if body["episode"] is not None and body["media"].split(":")[0] not in ("show", "anime"):
        raise RecordError("release.confirm names an episode of media without episodes")


# Release truth. What an imported release really holds, read from its files after import.
# Codec, HDR and audio values are names of their own rather than the words release titles
# use, so a receiver maps them to its own profile's words.
TRUTH_RESOLUTION = re.compile(r"^[1-9][0-9]{2,3}p$")
TRUTH_VIDEO_CODECS = ("hevc", "h264", "av1", "vp9", "mpeg4", "mpeg2", "vc1")
TRUTH_HDR = ("dv", "dv_hdr", "hdr10plus", "hdr10", "hlg", "sdr")
TRUTH_BIT_DEPTHS = (8, 10, 12)
TRUTH_AUDIO_CODEC = re.compile(r"^[a-z0-9_]{1,16}$")
TRUTH_MAX_AUDIO = 16
TRUTH_MAX_SUBTITLES = 32
TRUTH_MAX_CHANNELS = 24
# Longest runtime a measurement may report, in seconds.
TRUTH_MAX_RUNTIME = 2 * DAY_SECONDS
_LANGUAGE = re.compile(r"^[a-z]{2,3}$")


def isLanguage(value: Any) -> bool:
    return isinstance(value, str) and bool(_LANGUAGE.match(value))


TRUTH_AUDIO_FIELDS = {
    "codec": lambda value: value is None or (isinstance(value, str) and bool(TRUTH_AUDIO_CODEC.match(value))),
    "ch": _isBounded(1, TRUTH_MAX_CHANNELS, optional=True),
    "lang": lambda value: value is None or isLanguage(value),
}


def _isAudioList(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) <= TRUTH_MAX_AUDIO
        and all(isinstance(entry, dict) and all(field in entry for field in TRUTH_AUDIO_FIELDS) for entry in value)
        and all(check(entry[field]) for entry in value for field, check in TRUTH_AUDIO_FIELDS.items())
    )


def _isLanguageList(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) <= TRUTH_MAX_SUBTITLES
        and all(isLanguage(v) for v in value)
        and len(set(value)) == len(value)
    )


def _isOptionalMediaKey(value: Any) -> bool:
    return value is None or isMediaKey(value)


def _checkSeries(kind: str, body: Dict[str, Any]) -> None:
    """Season and episode only for an item of a series, and an episode only with its season."""
    media = body["media"]
    if media is None and (body["season"] is not None or body["episode"] is not None):
        raise RecordError(f"{kind} names a season or episode without an item")
    series = media is not None and media.split(":")[0] in ("show", "anime")
    if not series and (body["season"] is not None or body["episode"] is not None):
        raise RecordError(f"{kind} names a season or episode of media without episodes")
    if body["episode"] is not None and body["season"] is None:
        raise RecordError(f"{kind} names an episode without its season")


def _checkTruth(body: Dict[str, Any], created: int) -> None:
    if body["res"] is None and body["codec"] is None and not body["audio"]:
        raise RecordError("release.truth measures nothing")
    _checkSeries("release.truth", body)


def _checkTitleMatch(body: Dict[str, Any], created: int) -> None:
    _checkSeries("title.match", body)


# Subtitle facts. Which subtitle went with a release, never the subtitle itself. A subtitle a
# provider served is named by the provider and its id there, one that came inside the torrent
# by the digest of its file.
SUBTITLE_PROVIDERS = (
    "podnapisi",
    "opensubtitlescom",
    "opensubtitles",
    "addic7ed",
    "gestdown",
    "tvsubtitles",
    "bsplayer",
    "napiprojekt",
    "bundled",
)
# How the subtitle was matched to the release: by the video file hash, by release group,
# by title only, or as a file that came inside the torrent.
SUBTITLE_SYNC = ("hash", "release", "title", "bundled")
_SUBTITLE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def _checkSubtitle(body: Dict[str, Any], created: int) -> None:
    bundled = body["provider"] == "bundled"
    if bundled != (body["sync"] == "bundled"):
        raise RecordError("subtitle.fact is synced as bundled only for a subtitle that came inside the torrent")
    if bundled and (body["sub"] is not None or body["digest"] is None):
        raise RecordError("subtitle.fact names a bundled subtitle by the digest of its file only")
    if not bundled and body["sub"] is None:
        raise RecordError("subtitle.fact names a provider's subtitle by its id")
    if body["episode"] is not None and body["season"] is None:
        raise RecordError("subtitle.fact names an episode without its season")


# Skip markers and subtitle delays, see markers and offsets. Each names one video file of a
# torrent by the torrent's hash and the file's size in bytes, since every member holding the
# torrent holds that file with the same bytes. Times are whole milliseconds.
MAX_FILE_SIZE = 2**53
MARKER_KINDS = ("intro", "recap", "credits", "preview")
MARKER_MAX_MS = 2 * DAY_SECONDS * 1000
SUBTITLE_OFFSET_MAX_MS = 10 * 60 * 1000
# s:<stream index> names an embedded subtitle track, d:<SHA-256 of the file> a subtitle file.
_SUBTITLE_TRACK = re.compile(r"^s:[0-9]{1,4}$|^d:[0-9a-f]{64}$")


def _isMarkerList(value: Any) -> bool:
    if not isinstance(value, list) or not 1 <= len(value) <= len(MARKER_KINDS):
        return False
    inRange = _isBounded(0, MARKER_MAX_MS)
    for entry in value:
        if not isinstance(entry, dict) or set(entry) != {"kind", "start", "end"}:
            return False
        if entry["kind"] not in MARKER_KINDS or not inRange(entry["start"]) or not inRange(entry["end"]):
            return False
        if entry["end"] <= entry["start"]:
            return False
    return len({entry["kind"] for entry in value}) == len(value)


def isSubtitleTrack(value: Any) -> bool:
    return isinstance(value, str) and bool(_SUBTITLE_TRACK.match(value))


# A backup.hold record lives this many days and is republished well before it expires.
BACKUP_HOLD_LIFETIME_DAYS = 7

# Global release facts, see globalrecords. Each entry carries a torrent's hash, the digest of its
# normalized title in place of the title, its size, the built-in site that listed it, the
# seeders and leechers that site listed, and when it was seen there. Every entry of one record
# falls in one bundle block of key positions in the global keyspace, which globalrecords checks.
HASHED_MAX_BYTES = 32 * 1024
HASHED_MAX_ENTRIES = 200
HASHED_ENTRY_FIELDS = {
    "hash": isInfoHash,
    "name": lambda value: isinstance(value, str) and bool(_HEX_DIGEST.match(value)),
    "size": lambda value: value is None
    or (isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_RELEASE_SIZE),
    "site": lambda value: isinstance(value, str) and value in SEARCH_SITES,
    "seeders": _isCount,
    "leechers": _isCount,
    "seen": _isTime,
}


def _checkHashedBundle(body: Dict[str, Any], created: int) -> None:
    _checkEntries(body, created, HASHED_ENTRY_FIELDS, HASHED_MAX_ENTRIES, "seen", BUNDLE_SEEN_MAX_AGE_DAYS)


# Global search cache facts, see globaluse. One search of a title from a popular list on one
# built-in site, keyed by the digest of the media type and normalized query, with the time, the
# result count and the hashes of the results with the most seeders. Only titles on the popular
# lists proactive indexing reads are ever published, never a readable query.
SEARCHED_MAX_HASHES = 50
SEARCHED_MAX_AGE_DAYS = 7


def _isSearchedHashes(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) <= SEARCHED_MAX_HASHES
        and all(isInfoHash(v) for v in value)
        and len(set(value)) == len(value)
    )


def _checkSearched(body: Dict[str, Any], created: int) -> None:
    at = body["at"]
    if at > created + CLOCK_SKEW_SECONDS or at < created - SEARCHED_MAX_AGE_DAYS * DAY_SECONDS:
        raise RecordError("search.hashed field at is out of range")
    if len(body["hashes"]) > body["count"]:
        raise RecordError("search.hashed lists more hashes than results")


# Network coordinates, see vivaldi. Each part is in hundredths of a millisecond and the error
# in thousandths, so the record holds only integers and its canonical form is exact.
COORD_MAX = 100_000_000
COORD_ERROR_MAX = 1500

# The kinds this version understands.
KINDS: Dict[str, KindRule] = {
    # Added by an admin. Grants membership to a key.
    "member.add": KindRule({"key": _isKey, "name": _isName, "admin": _isBool}, 3650, 200),
    # Added by an admin. Ends a key's membership. Every later record from that key is refused.
    "member.revoke": KindRule({"key": _isKey}, 3650, 200),
    # Published by a member. Where that member accepts mesh connections right now. The host is
    # a globally routable IP address, see _isHost, like the host of peer.address.
    "address": KindRule({"host": _isHost, "port": _isPort}, 30, 500),
    # Published by a member. A torrent its validator failed for executable files, or one
    # its administrator marked fake. Only the hash and the reason, never a title or link.
    "malware": KindRule({"info_hash": isInfoHash, "reason": _isMalwareReason}, 90, 100),
    # Published by a member. A stalled torrent whose public trackers report no seeders.
    "dead": KindRule({"info_hash": isInfoHash, "seeders": _isCount, "leechers": _isCount}, 7, 300),
    # Published by a member. A change in whether a built-in public indexer answers searches.
    "indexer.status": KindRule({"site": _isSite, "state": _isIndexerState}, 2, 50),
    # Added by the owner. Names a member as co-owner, or ends that role. A co-owner may also
    # sign its own record with active false to step down.
    "mesh.coowner": KindRule({"key": _isKey, "active": _isBool}, 3650, 50),
    # Signed by a member's current key. Moves its membership and roles to the new key. proof
    # is the new key's signature over rotationStatement, so both keys took part.
    "key.rotate": KindRule({"new": _isKey, "proof": _isSignature}, 3650, 20),
    # Signed by a member about its own key. Ends that key in the mesh for good, and every
    # record it ever signed stops counting.
    "key.revoke": KindRule({}, 3650, 20),
    # Signed by a member. Asks every member to delete what it wrote up to now, apart from the
    # membership records the mesh needs, and to stop relaying it.
    "forget": KindRule({}, 3650, 5),
    # Published by a member. Many release facts under one signature, see RELEASE_ENTRY_FIELDS.
    # A member republishes a release before its bundle expires while the release stays fresh.
    "release.bundle": KindRule(
        {"entries": _isEntryList}, 30, 2000, maxBytes=BUNDLE_MAX_BYTES, bodyCheck=_checkReleaseBundle
    ),
    # Published by a member. Tracker scrape results for torrents the mesh shared, see
    # SEEDER_ENTRY_FIELDS.
    "release.seeders": KindRule(
        {"entries": _isEntryList}, 7, 3000, maxBytes=SEEDERS_MAX_BYTES, bodyCheck=_checkSeederBundle
    ),
    # Published by a member. The shared work it takes part in: how many titles of each type
    # its proactive indexing list holds, all zero when it is left out of that split, the
    # built-in RSS feeds it polls in the RSS split, and its RSS interval in minutes. A
    # member republishes it daily, so one that goes away drops out of both splits.
    "mesh.work": KindRule({"proactive": _isProactiveCounts, "rss": _isFeedList, "every": _isMinutes}, 3, 50),
    # Published by a member taking part in the RSS split. When its RSS task last ran and the
    # built-in feeds it polled since its previous report, with the time and item count of each.
    "rss.poll": KindRule({"ran": _isTime, "feeds": _isPollList}, 1, 400, bodyCheck=_checkPoll),
    # Published by a member. Searches it finished on built-in sites, each as a keyed digest of
    # the normalized query and media type, the site, the time and the result count. The key
    # is derived from the mesh id, so nobody outside the mesh can test a guess against it,
    # and the readable query is never sent.
    "search.cache": KindRule(
        {"entries": _isEntryList}, SEARCH_MAX_AGE_DAYS, 500, maxBytes=SEARCH_MAX_BYTES, bodyCheck=_checkSearches
    ),
    # Published by a member that shares its have list. Where its qBittorrent accepts peer
    # connections, beside the mesh address. This is a kind of its own because the address
    # kind allows exactly its two fields, so older members refuse an address with a third.
    "peer.address": KindRule({"host": _isHost, "port": _isPort}, 30, 500),
    # Published by a member while it lets members download from it, and once more with serving
    # false when it stops. Whether members may ask it who has a torrent and ask it to raise
    # upload slots, and whether it re-adds releases from its library for them. Only versions
    # that answer those messages write it, so a member sends them only to an author of one.
    "peer.serve": KindRule({"serving": _isBool, "reseed": _isBool}, PEER_SERVE_LIFETIME_DAYS, 50),
    # Published by a member that shares its have list. One part of a snapshot of the hashes
    # it seeds and downloads now. snap is shared by every part of one snapshot and grows
    # with each new one. Every hash is checked against the sharing rules.
    "have": KindRule(
        {
            "snap": _isBounded(1, 2**53),
            "part": _isBounded(0, HAVE_MAX_PARTS - 1),
            "parts": _isBounded(1, HAVE_MAX_PARTS),
            "seeding": _isHashList,
            "downloading": _isHashList,
        },
        1,
        2000,
        maxBytes=HAVE_MAX_BYTES,
        bodyCheck=_checkHave,
        maxLifetimeSeconds=HAVE_LIFETIME_SECONDS,
    ),
    # Published by a member. How a download of a release went for one title: imported, failed
    # validation with a reason category, or wrong content when the files named another title.
    # The season and episode are set for an episode or a season of a series.
    "release.confirm": KindRule(
        {
            "info_hash": isInfoHash,
            "media": isMediaKey,
            "season": _isBounded(0, MAX_SEASON, optional=True),
            "episode": _isBounded(0, MAX_EPISODE, optional=True),
            "outcome": lambda value: isinstance(value, str) and value in CONFIRM_OUTCOMES,
            "reason": lambda value: value is None or (isinstance(value, str) and value in CONFIRM_REASONS),
        },
        90,
        300,
        bodyCheck=_checkConfirm,
    ),
    # Published by a member. The average speed and the active download time a finished
    # download of a release took on that member.
    "release.speed": KindRule(
        {"info_hash": isInfoHash, "speed": _isBounded(1, MAX_SPEED), "seconds": _isBounded(1, MAX_DOWNLOAD_SECONDS)},
        30,
        300,
    ),
    # Published by a member after an import. What the files of a release really hold: the
    # measured resolution, video codec, HDR format and bit depth, every audio stream's codec,
    # channel count and language, the subtitle languages, the runtime in seconds, and whether
    # the resolution its title claims is the one measured. The item and the season and
    # episode are set when the member names what it imported the files as.
    "release.truth": KindRule(
        {
            "info_hash": isInfoHash,
            "media": _isOptionalMediaKey,
            "season": _isBounded(0, MAX_SEASON, optional=True),
            "episode": _isBounded(0, MAX_EPISODE, optional=True),
            "res": lambda value: value is None or (isinstance(value, str) and bool(TRUTH_RESOLUTION.match(value))),
            "codec": lambda value: value is None or (isinstance(value, str) and value in TRUTH_VIDEO_CODECS),
            "hdr": lambda value: value is None or (isinstance(value, str) and value in TRUTH_HDR),
            "depth": lambda value: value is None or (_isBounded(8, 12)(value) and value in TRUTH_BIT_DEPTHS),
            "audio": _isAudioList,
            "subs": _isLanguageList,
            "runtime": _isBounded(1, TRUTH_MAX_RUNTIME, optional=True),
            "matched": lambda value: value is None or _isBool(value),
        },
        90,
        300,
        bodyCheck=_checkTruth,
    ),
    # Published by a member that matched a release to a library title by hand, in the import
    # queue or by downloading it from an interactive search, when its own matcher would not
    # have. name is the digest of the normalized release name, see titles.nameDigest.
    "title.match": KindRule(
        {
            "info_hash": isInfoHash,
            "name": lambda value: isinstance(value, str) and bool(_HEX_DIGEST.match(value)),
            "media": isMediaKey,
            "season": _isBounded(0, MAX_SEASON, optional=True),
            "episode": _isBounded(0, MAX_EPISODE, optional=True),
        },
        90,
        200,
        bodyCheck=_checkTitleMatch,
    ),
    # Published by a member. A subtitle that went with a release: the provider and its id
    # there, or bundled with the digest of a file that came inside the torrent, its language,
    # and how it was matched to the release. Never the subtitle text.
    "subtitle.fact": KindRule(
        {
            "info_hash": isInfoHash,
            "provider": lambda value: isinstance(value, str) and value in SUBTITLE_PROVIDERS,
            "sub": lambda value: value is None or (isinstance(value, str) and bool(_SUBTITLE_ID.match(value))),
            "digest": lambda value: value is None or (isinstance(value, str) and bool(_HEX_DIGEST.match(value))),
            "lang": isLanguage,
            "sync": lambda value: isinstance(value, str) and value in SUBTITLE_SYNC,
            "season": _isBounded(0, MAX_SEASON, optional=True),
            "episode": _isBounded(0, MAX_EPISODE, optional=True),
        },
        90,
        500,
        bodyCheck=_checkSubtitle,
    ),
    # Published by a member after analyzing a video file. The intro, recap, credits and
    # preview stretches of one file of a release, in milliseconds.
    "media.markers": KindRule(
        {"info_hash": isInfoHash, "size": _isBounded(1, MAX_FILE_SIZE), "markers": _isMarkerList},
        90,
        1000,
    ),
    # Published by a member that set a subtitle delay. The delay in milliseconds one subtitle
    # track of one file of a release needed, with the track's language. Never the subtitle.
    "subtitle.offset": KindRule(
        {
            "info_hash": isInfoHash,
            "size": _isBounded(1, MAX_FILE_SIZE),
            "track": isSubtitleTrack,
            "lang": lambda value: value is None or isLanguage(value),
            "offset": _isBounded(-SUBTITLE_OFFSET_MAX_MS, SUBTITLE_OFFSET_MAX_MS),
        },
        90,
        1000,
    ),
    # Published by a member of an invite mesh while it holds encrypted settings backups for
    # members, and once more with holding false when it stops. Only versions that answer the
    # backup messages write it, so a member sends them only to an author of one. See backup.
    "backup.hold": KindRule({"holding": _isBool}, BACKUP_HOLD_LIFETIME_DAYS, 50),
    # Published by a node of the global mesh only, never in an invite mesh. Release facts with
    # a digest of each title in place of the title, see HASHED_ENTRY_FIELDS and globalrecords.
    "release.hashed": KindRule(
        {"entries": _isEntryList}, 30, 2000, maxBytes=HASHED_MAX_BYTES, bodyCheck=_checkHashedBundle
    ),
    # Published by a node of the global mesh only, never in an invite mesh. One search of a
    # popular list title on a built-in site, see _checkSearched and globaluse.
    "search.hashed": KindRule(
        {
            "key": lambda value: isinstance(value, str) and bool(_HEX_DIGEST.match(value)),
            "site": lambda value: isinstance(value, str) and value in SEARCH_SITES,
            "at": _isTime,
            "count": _isItemCount,
            "hashes": _isSearchedHashes,
        },
        SEARCHED_MAX_AGE_DAYS,
        2000,
        bodyCheck=_checkSearched,
    ),
    # Published by a member of an invite mesh. Its network coordinate, from which members
    # estimate the latency to it, see vivaldi. Republished when it moved and at most a few
    # times an hour.
    "node.coord": KindRule(
        {
            "x": _isBounded(-COORD_MAX, COORD_MAX),
            "y": _isBounded(-COORD_MAX, COORD_MAX),
            "h": _isBounded(0, COORD_MAX),
            "e": _isBounded(0, COORD_ERROR_MAX),
        },
        1,
        100,
    ),
}

# Kinds that only the global mesh carries. An invite mesh refuses them.
GLOBAL_ONLY_KINDS = frozenset({"release.hashed", "search.hashed"})

# Kinds that carry a member's network coordinate in an invite mesh.
COORD_KINDS = frozenset({"node.coord"})

# Kinds that describe what an imported release holds and how it was matched, see truth,
# titles, subtitles, markers and offsets. Each names a torrent, so it is checked like TORRENT_KINDS.
INSIGHT_KINDS = frozenset({"release.truth", "title.match", "subtitle.fact", "media.markers", "subtitle.offset"})

# Kinds about shared work, see work and searchcache. A record of one of these that this
# instance wrote names only built-in sites, and each is checked at the send boundary.
WORK_KINDS = frozenset({"mesh.work", "rss.poll", "search.cache"})

# Kinds that arrive too often for each one received to go in the activity log.
QUIET_KINDS = frozenset({"rss.poll", "have", "node.coord"})

# Kinds whose body is a list of entries about many torrents. Their entries are checked
# against the sharing rules before writing and again before sending, like TORRENT_KINDS.
BUNDLE_KINDS = frozenset({"release.bundle", "release.seeders", "have"})

# Kinds about peer intros, see peers. A have record is shared in a mesh only while the have
# list is shared there, and a peer.address record while the have list is shared or members may
# download from this instance there.
PEER_KINDS = frozenset({"peer.address", "have"})

# Kinds about serving members, see serve. A peer.serve record that says serving goes to a mesh
# only while members may download from this instance there, and one that says it stopped
# always may, since it carries nothing but that.
SERVE_KINDS = frozenset({"peer.serve"})

# Kinds about the encrypted settings backup, see backup. A backup.hold record goes only to an
# invite mesh, and one that says holding only while this instance holds backups there.
BACKUP_KINDS = frozenset({"backup.hold"})

# Largest canonical record of any kind, checked before the kind is known.
MAX_ANY_RECORD_BYTES = max(rule.maxBytes for rule in KINDS.values())

# Kinds that define who belongs to a mesh and in which role. They are applied before other
# kinds in a batch, and are never deleted by a forget request.
MEMBERSHIP_KINDS = frozenset({"member.add", "member.revoke", "mesh.coowner", "key.rotate", "key.revoke", "forget"})

# Kinds a key that was revoked or rotated still signed and that must keep travelling, so a
# member that missed the change can learn it.
KEY_KINDS = frozenset({"key.rotate", "key.revoke"})

ROTATION_CONTEXT = "kinora-mesh-rotate|v1|"


def rotationStatement(oldKey: str, newKey: str) -> bytes:
    """The bytes the new key signs to agree to take over from the old key."""
    return (ROTATION_CONTEXT + oldKey + "|" + newKey).encode("utf-8")


def verifyRotationProof(oldKey: str, newKey: str, proof: str) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(newKey)).verify(
            bytes.fromhex(proof), rotationStatement(oldKey, newKey)
        )
    except InvalidSignature, ValueError:
        return False
    return True


# Kinds whose body names a torrent. Each one is checked against the sharing rules before
# it is written and again before it is sent.
TORRENT_KINDS = frozenset(kind for kind, rule in KINDS.items() if "info_hash" in rule.fields)

# Longest lifetime accepted for a kind this version does not know, the longest any known kind has.
MAX_LIFETIME_DAYS = max(rule.maxLifetimeDays for rule in KINDS.values())

# Limits on records of kinds this version does not know, per author across all meshes. They
# are stored and relayed only, so the limits bound what a member can make this instance hold.
UNKNOWN_KIND_AUTHOR_BYTES = 1024 * 1024
UNKNOWN_KIND_DAILY_LIMIT = 500

# Largest total of unexpired records of known kinds one author may make this instance hold,
# across all meshes, in bytes of canonical text. mesh_author_bytes keeps the running total.
AUTHOR_BYTES_LIMIT = 256 * 1024 * 1024


def isKnownKind(kind: str) -> bool:
    return kind in KINDS


def canonical(value: Dict[str, Any]) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def recordId(payload: str, signature: str) -> str:
    return hashlib.sha256((payload + signature).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Record:
    meshUid: str
    kind: str
    author: str
    seq: int
    created: int
    expires: int
    body: Dict[str, Any]
    payload: str
    signature: str

    @property
    def recordId(self) -> str:
        return recordId(self.payload, self.signature)

    @property
    def known(self) -> bool:
        """Whether this version knows the kind. Only known kinds have a checked body and are applied."""
        return self.kind in KINDS


def build(
    meshUid: str,
    kind: str,
    author: str,
    body: Dict[str, Any],
    sign: Callable[[bytes], bytes],
    seq: Optional[int] = None,
    lifetimeDays: Optional[int] = None,
    lifetimeSeconds: Optional[int] = None,
) -> Record:
    """Create and sign a record. seq defaults to the current time in milliseconds."""
    rule = KINDS.get(kind)
    if rule is None:
        raise RecordError(f"unknown kind {kind}")
    created = int(time.time())
    if lifetimeSeconds is None:
        lifetimeSeconds = (lifetimeDays or rule.maxLifetimeDays) * DAY_SECONDS
    lifetime = min(lifetimeSeconds, rule.lifetimeSeconds)
    value = {
        "v": RECORD_VERSION,
        "mesh": meshUid,
        "kind": kind,
        "author": author,
        "seq": seq if seq is not None else int(time.time() * 1000),
        "created": created,
        "expires": created + lifetime,
        "body": body,
    }
    payload = canonical(value)
    signature = sign(payload.encode("utf-8")).hex()
    return parse(payload, signature)


def _parseEnvelope(payload: str, signature: str, now: Optional[int]) -> Dict[str, Any]:
    """Check the parts every record has, whatever its kind, and return the decoded value."""
    if not isinstance(payload, str) or not isinstance(signature, str):
        raise RecordError("record is not text")
    raw = payload.encode("utf-8")
    if len(raw) > MAX_ANY_RECORD_BYTES:
        raise RecordError("record is too large")
    try:
        value = json.loads(payload)
    except (ValueError, RecursionError) as e:
        raise RecordError("record is not JSON") from e
    if not isinstance(value, dict) or canonical(value) != payload:
        raise RecordError("record is not in canonical form")
    if not _ENVELOPE_FIELDS <= set(value):
        raise RecordError("record lacks an envelope field")
    if value["v"] != RECORD_VERSION or isinstance(value["v"], bool):
        raise RecordError(f"unsupported record version {str(value['v'])[:16]}")
    if not isinstance(value["kind"], str) or not _KIND.match(value["kind"]):
        raise RecordError("bad kind name")
    # Only a known kind may use a larger limit than the default.
    rule = KINDS.get(value["kind"])
    if len(raw) > (rule.maxBytes if rule else MAX_RECORD_BYTES):
        raise RecordError("record is too large")
    if not isinstance(value["mesh"], str) or not _MESH_UID.match(value["mesh"]):
        raise RecordError("bad mesh id")
    if not _isKey(value["author"]):
        raise RecordError("bad author key")
    for field in ("seq", "created", "expires"):
        if not isinstance(value[field], int) or isinstance(value[field], bool) or value[field] < 0:
            raise RecordError(f"bad {field}")
    if not isinstance(value["body"], dict):
        raise RecordError("record body is not an object")

    current = int(time.time()) if now is None else now
    if value["created"] > current + CLOCK_SKEW_SECONDS:
        raise RecordError("record is dated in the future")
    if value["expires"] <= current:
        raise RecordError("record has expired")
    if value["expires"] - value["created"] > MAX_LIFETIME_DAYS * DAY_SECONDS:
        raise RecordError("record lifetime is too long")

    if not re.fullmatch(r"[0-9a-f]{128}", signature):
        raise RecordError("bad signature encoding")
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(value["author"])).verify(bytes.fromhex(signature), raw)
    except InvalidSignature as e:
        raise RecordError("signature does not verify") from e
    return value


def _checkBody(kind: str, rule: KindRule, value: Dict[str, Any]) -> Dict[str, Any]:
    """Check a known kind's body and return it with only the fields the kind lists."""
    body = value["body"]
    missing = [field for field in rule.fields if field not in body]
    if missing:
        raise RecordError(f"{kind} body lacks the field {missing[0]}")
    known = {field: body[field] for field in rule.fields}
    for field, check in rule.fields.items():
        if not check(known[field]):
            raise RecordError(f"{kind} body field {field} is invalid")
    if value["expires"] - value["created"] > rule.lifetimeSeconds:
        raise RecordError("record lifetime is too long")
    if rule.bodyCheck is not None:
        rule.bodyCheck(known, value["created"])
    return known


def parse(payload: str, signature: str, now: Optional[int] = None) -> Record:
    """
    Check a received record and return it, or raise RecordError. The envelope is checked for
    every kind, the body only for kinds this version knows. See Record.known.
    """
    value = _parseEnvelope(payload, signature, now)
    kind = value["kind"]
    body = value["body"]
    rule = KINDS.get(kind)
    if rule is not None:
        body = _checkBody(kind, rule, value)

    return Record(
        meshUid=value["mesh"],
        kind=kind,
        author=value["author"],
        seq=value["seq"],
        created=value["created"],
        expires=value["expires"],
        body=body,
        payload=payload,
        signature=signature,
    )
