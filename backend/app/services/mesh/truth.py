"""
Release truth shared between the members of an invite mesh.

After an import, Kinora reads the real attributes of the files with ffprobe. When the share
switch is on, it publishes one release.truth record per mesh with the measured resolution,
video codec, HDR format, bit depth, every audio stream's codec, channel count and language,
the subtitle languages of the streams and of the subtitle files imported beside the video,
the runtime, and whether the resolution the title claims is the one measured. It tells
members what this instance downloaded, so the share switch is off by default. Only releases
privacy.outgoingRelease allows go out, and the node checks each record again when sending.

Receivers keep one row per mesh, member and torrent, and count distinct other members per
measured value. A value counts once at least MIN_MEMBERS members agree on it and more members
agree on it than on any other value. Agreed values are used two ways:
- scoring. scoringView replaces what the profile scorer would have guessed from the title
  with the agreed values, so a "2160p" title that members measured as 1080p scores as 1080p.
  A value the title leaves out is not filled in.
  The profile's hard filters still read the title only, so mesh data never makes a release
  pass or fail a filter, and a measured value outside the profile's lists scores nothing
  rather than rejecting the release.
- manual search shows "Mesh verified" with the agreed values, and a warning when they differ
  from what the title claims, such as a lower resolution or a missing language.

Nothing here does anything while the mesh is off or the use switch is off.
"""

import dataclasses
import json
import logging
from typing import Any, Dict, Iterable, List, Optional, Tuple

import asyncpg

from app.services import release_vocab
from app.services.languages import languageName, normalizeLanguage
from app.services.mesh import insight, records, reports
from app.services.release_vocab import channelWord
from app.services.mesh.records import Record

logger = logging.getLogger("kinora.mesh")

KIND = "release.truth"

# ffprobe codec names mapped to the names a record carries.
VIDEO_CODECS = {
    "hevc": "hevc",
    "h265": "hevc",
    "h264": "h264",
    "avc": "h264",
    "av1": "av1",
    "vp9": "vp9",
    "mpeg4": "mpeg4",
    "msmpeg4v3": "mpeg4",
    "mpeg2video": "mpeg2",
    "vc1": "vc1",
}
# MetadataExtractor dynamic range names mapped to the names a record carries.
HDR_NAMES = {"DV": "dv", "DV HDR": "dv_hdr", "HDR10+": "hdr10plus", "HDR10": "hdr10", "HLG": "hlg", "SDR": "sdr"}

# Profile words for each measured video codec family, in release_vocab's order. Records name
# XviD and DivX by their ffprobe family mpeg4.
_RECORD_FAMILY = {"xvid": "mpeg4"}
CODEC_WORDS: Dict[str, Tuple[str, ...]] = {}
for _word, _family in release_vocab.CODEC_FAMILIES.items():
    _recordFamily = _RECORD_FAMILY.get(_family, _family)
    CODEC_WORDS[_recordFamily] = CODEC_WORDS.get(_recordFamily, ()) + (_word,)
CODEC_FAMILY = {word.lower(): family for family, words in CODEC_WORDS.items() for word in words}
CODEC_LABELS = {family: words[0] for family, words in CODEC_WORDS.items()}

HDR_WORDS = {
    "dv": "Dolby Vision",
    "dv_hdr": "DV HDR",
    "hdr10plus": "HDR10+",
    "hdr10": "HDR10",
    "hlg": "HLG",
    "sdr": "SDR",
}

# Which measured audio codecs each audio word a release name carries stands for. A Dolby
# Digital title also fits an E-AC-3 track, and an Atmos title fits TrueHD or E-AC-3.
AUDIO_FAMILY = {
    "AAC": {"aac"},
    "AC3": {"ac3", "eac3"},
    "EAC3": {"eac3"},
    "DTS": {"dts"},
    "DTS-HD MA": {"dts"},
    "TrueHD": {"truehd"},
    "Dolby Atmos": {"truehd", "eac3"},
    "FLAC": {"flac"},
    "PCM": {"pcm"},
    "Opus": {"opus"},
    "MP3": {"mp3"},
}
# Which measured audio codec names a release when its title names one the files do not hold.
AUDIO_PREFERENCE = ("truehd", "dts", "flac", "pcm", "eac3", "ac3", "opus", "aac", "vorbis", "mp3", "mp2")
# Profile words for each measured audio codec.
AUDIO_WORDS = {codec: release_vocab.audioCodecWord(codec) for codec in AUDIO_PREFERENCE}


def _languageList(codes: Iterable[str]) -> str:
    names = [languageName(c) for c in codes]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _audioCodec(value: Any) -> Optional[str]:
    codec = str(value or "").strip().lower()
    if codec.startswith("pcm_"):
        codec = "pcm"
    return codec if records.TRUTH_AUDIO_CODEC.match(codec or "-") else None


def _claimedResolution(title: str) -> Optional[str]:
    return release_vocab.parseVideoTitle(title or "")["quality"]


def truthBody(
    meta: Optional[Dict[str, Any]],
    title: Optional[str],
    infoHash: str,
    mediaKeyValue: Optional[str] = None,
    season: Optional[int] = None,
    episode: Optional[int] = None,
    sidecarLanguages: Iterable[Any] = (),
) -> Optional[Dict[str, Any]]:
    """A release.truth body from MetadataExtractor output, or None when the files measured nothing usable."""
    if not meta or not records.isInfoHash(infoHash):
        return None
    video = meta.get("video") or {}
    resolution = meta.get("quality")
    resolution = resolution if isinstance(resolution, str) and records.TRUTH_RESOLUTION.match(resolution) else None
    codec = VIDEO_CODECS.get(str(video.get("codec") or "").lower())
    depth = video.get("bit_depth") if video.get("bit_depth") in records.TRUTH_BIT_DEPTHS else None
    hdr = HDR_NAMES.get(video.get("dynamic_range") or "") if video else None
    audio = []
    for stream in (meta.get("audio") or [])[: records.TRUTH_MAX_AUDIO]:
        channels = stream.get("channels")
        audio.append(
            {
                "codec": _audioCodec(stream.get("codec")),
                "ch": channels if isinstance(channels, int) and 1 <= channels <= records.TRUTH_MAX_CHANNELS else None,
                "lang": normalizeLanguage(stream.get("language")),
            }
        )
    subtitleLanguages = [normalizeLanguage(s.get("language")) for s in meta.get("subtitles") or []]
    subtitleLanguages += [normalizeLanguage(code) for code in sidecarLanguages]
    subs = sorted({code for code in subtitleLanguages if code})[: records.TRUTH_MAX_SUBTITLES]
    duration = meta.get("duration")
    runtime = int(duration) if isinstance(duration, (int, float)) and duration >= 1 else None
    if runtime is not None and runtime > records.TRUTH_MAX_RUNTIME:
        runtime = None
    claimed = _claimedResolution(title or "")
    series = bool(mediaKeyValue) and mediaKeyValue.split(":")[0] in ("show", "anime")
    body = {
        "info_hash": infoHash.lower(),
        "media": mediaKeyValue if records.isMediaKey(mediaKeyValue) else None,
        "season": season if series and isinstance(season, int) and 0 <= season <= records.MAX_SEASON else None,
        "episode": None,
        "res": resolution,
        "codec": codec,
        "hdr": hdr,
        "depth": depth,
        "audio": audio,
        "subs": subs,
        "runtime": runtime,
        "matched": (claimed == resolution) if claimed and resolution else None,
    }
    if body["season"] is not None and isinstance(episode, int) and 0 <= episode <= records.MAX_EPISODE:
        body["episode"] = episode
    if body["media"] is None:
        body["season"] = body["episode"] = None
    if body["res"] is None and body["codec"] is None and not body["audio"]:
        return None
    return body


async def noteImport(
    conn: asyncpg.Connection,
    infoHash: Optional[str],
    mediaType: Optional[str],
    mediaId: Optional[int],
    meta: Optional[Dict[str, Any]],
    title: Optional[str],
    season: Optional[int] = None,
    episode: Optional[int] = None,
    sidecarLanguages: Iterable[Any] = (),
    identity: Any = None,
) -> int:
    """Share what an imported release really holds. Returns the meshes written. Never raises."""
    try:
        if not infoHash or not meta or not await insight.sharingOn(conn, KIND):
            return 0
        from app.services.mesh import convergence

        key = await convergence.mediaKey(conn, mediaType, mediaId)
        body = truthBody(meta, title, infoHash, key, season, episode, sidecarLanguages)
        if body is None:
            return 0
        identity = identity or await insight.loadIdentity(conn)
        return await insight.publish(conn, identity, KIND, body)
    except Exception as e:
        logger.warning(f"Could not share the measured attributes of torrent {(infoHash or '')[:8]}. {e}")
        return 0


# Receiving


async def applyRecord(conn: asyncpg.Connection, meshId: int, record: Record) -> None:
    body = record.body
    created, seq, expires = insight.recordTimes(record)
    languages = sorted({a["lang"] for a in body["audio"] if a["lang"]})
    await conn.execute(
        """
        INSERT INTO mesh_release_truth
            (mesh_id, author_key, info_hash, media_key, season, episode, resolution, video_codec, hdr,
             bit_depth, audio, audio_languages, subtitle_languages, runtime, matched,
             record_created_at, record_seq, expires_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::text::jsonb, $12, $13, $14, $15, $16, $17, $18)
        ON CONFLICT (mesh_id, author_key, info_hash) DO UPDATE SET
            media_key = EXCLUDED.media_key, season = EXCLUDED.season, episode = EXCLUDED.episode,
            resolution = EXCLUDED.resolution, video_codec = EXCLUDED.video_codec, hdr = EXCLUDED.hdr,
            bit_depth = EXCLUDED.bit_depth, audio = EXCLUDED.audio, audio_languages = EXCLUDED.audio_languages,
            subtitle_languages = EXCLUDED.subtitle_languages, runtime = EXCLUDED.runtime,
            matched = EXCLUDED.matched, record_created_at = EXCLUDED.record_created_at,
            record_seq = EXCLUDED.record_seq, expires_at = EXCLUDED.expires_at
        WHERE (mesh_release_truth.record_created_at, mesh_release_truth.record_seq)
              < (EXCLUDED.record_created_at, EXCLUDED.record_seq)
        """,
        meshId,
        record.author,
        body["info_hash"],
        body["media"],
        body["season"],
        body["episode"],
        body["res"],
        body["codec"],
        body["hdr"],
        body["depth"],
        json.dumps(body["audio"], separators=(",", ":")),
        languages,
        body["subs"],
        body["runtime"],
        body["matched"],
        created,
        seq,
        expires,
    )


def _summary(body: Dict[str, Any]) -> str:
    parts = [body.get("res") or "unknown resolution"]
    if body.get("codec"):
        parts.append(CODEC_LABELS.get(body["codec"], body["codec"]))
    languages = sorted({a["lang"] for a in body.get("audio") or [] if a.get("lang")})
    if languages:
        parts.append(f"{_languageList(languages)} audio")
    return ", ".join(parts)


def describe(record: Record, received: bool) -> str:
    body = record.body
    short = body["info_hash"][:8]
    if received:
        return f"A member measured torrent {short} as {_summary(body)}"
    return f"Shared that torrent {short} measured as {_summary(body)}"


# Lookups

# The attributes counted across members, each read from one received row.
ATTRIBUTES = ("res", "codec", "hdr", "depth", "channels", "audio_codecs", "audio_languages", "subs", "matched")


def _rowValues(row: Any) -> Dict[str, Any]:
    audio = row["audio"]
    if isinstance(audio, str):
        audio = json.loads(audio)
    audio = audio if isinstance(audio, list) else []
    channels = [a.get("ch") for a in audio if isinstance(a, dict) and isinstance(a.get("ch"), int)]
    codecs = sorted({a.get("codec") for a in audio if isinstance(a, dict) and a.get("codec")})
    return {
        "res": row["resolution"],
        "codec": row["video_codec"],
        "hdr": row["hdr"],
        "depth": row["bit_depth"],
        "channels": max(channels) if channels else None,
        "audio_codecs": tuple(codecs) or None,
        "audio_languages": tuple(sorted(row["audio_languages"] or [])) or None,
        "subs": tuple(sorted(row["subtitle_languages"] or [])) or None,
        "matched": row["matched"],
    }


def agree(valuesByMember: List[Dict[str, Any]], minMembers: int = insight.MIN_MEMBERS) -> Dict[str, Any]:
    """
    The value of each attribute that at least minMembers members measured and more members
    measured than any other value. Attributes without such a value are left out.
    """
    agreed: Dict[str, Any] = {}
    for attribute in ATTRIBUTES:
        counts: Dict[Any, int] = {}
        for values in valuesByMember:
            value = values.get(attribute)
            if value is not None:
                counts[value] = counts.get(value, 0) + 1
        if not counts:
            continue
        ranked = sorted(counts.items(), key=lambda item: item[1], reverse=True)
        top, n = ranked[0]
        if n >= minMembers and (len(ranked) == 1 or ranked[1][1] < n):
            agreed[attribute] = list(top) if isinstance(top, tuple) else top
            agreed.setdefault("_members", {})[attribute] = n
    return agreed


async def consensus(conn: asyncpg.Connection, infoHashes: Iterable[Optional[str]]) -> Dict[str, Dict[str, Any]]:
    """
    Per hash, the attributes other members agree on, with members holding the number of
    distinct members that measured the hash at all. Empty while the use switch is off.
    """
    hashes = sorted({h.lower() for h in infoHashes if isinstance(h, str) and records.isInfoHash(h.lower())})
    if not hashes:
        return {}
    settings = await reports.featureSettings(conn)
    if not reports.featureOn(settings, KIND, use=True):
        return {}
    rows = await conn.fetch(
        f"""
        SELECT DISTINCT ON (r.info_hash, r.author_key)
               r.info_hash, r.author_key, r.resolution, r.video_codec, r.hdr, r.bit_depth, r.audio,
               r.audio_languages, r.subtitle_languages, r.matched
        FROM mesh_release_truth r {insight.ACTIVE_JOIN}
        WHERE r.info_hash = ANY($1::text[]) AND {insight.ACTIVE_WHERE}
        ORDER BY r.info_hash, r.author_key, r.record_created_at DESC
        """,
        hashes,
        settings.get("public_key"),
    )
    byHash: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        byHash.setdefault(row["info_hash"], []).append(_rowValues(row))
    result = {}
    for infoHash, values in byHash.items():
        agreed = agree(values)
        if agreed:
            agreed["members"] = len(values)
            result[infoHash] = agreed
    return result


def annotate(releases: Iterable[Any], found: Dict[str, Dict[str, Any]]) -> None:
    """Attach each release's agreed attributes to its raw data, for scoringView and the search hint."""
    for release in releases:
        agreed = found.get((getattr(release, "info_hash", None) or "").lower())
        raw = release.raw_data if isinstance(getattr(release, "raw_data", None), dict) else {}
        if agreed:
            release.raw_data = {**raw, "mesh_truth": agreed}
        elif "mesh_truth" in raw:
            release.raw_data = {k: v for k, v in raw.items() if k != "mesh_truth"}


def _codecWord(family: str, profileCodecs: List[str]) -> str:
    words = CODEC_WORDS[family]
    return next((w for w in profileCodecs if w.lower() in {x.lower() for x in words}), words[0])


def _bestLanguage(languages: List[str], profileLanguages: Optional[List[str]]) -> str:
    for code in profileLanguages or []:
        if code in languages:
            return code
    return languages[0] if len(languages) == 1 else "multi"


def measuredFields(measured: Dict[str, Any], profile: Any = None, mediaType: Optional[str] = None) -> Dict[str, Any]:
    """Release fields in the profile's words for measured values, for a file this instance has."""
    fields: Dict[str, Any] = {}
    if isinstance(measured.get("res"), str):
        fields["quality"] = measured["res"]
    if measured.get("codec") in CODEC_WORDS:
        profileCodecs = profile.get_codecs_for_type(mediaType) if profile and mediaType else []
        fields["codec"] = _codecWord(measured["codec"], profileCodecs or [])
    if HDR_WORDS.get(measured.get("hdr")):
        fields["hdr"] = HDR_WORDS[measured["hdr"]]
    if channelWord(measured.get("channels")):
        fields["audio_channels"] = channelWord(measured["channels"])
    best = next((c for c in AUDIO_PREFERENCE if c in set(measured.get("audio_codecs") or [])), None)
    if best:
        fields["audio"] = AUDIO_WORDS[best]
    return fields


def scoringView(release: Any, profile: Any = None, mediaType: Optional[str] = None) -> Any:
    """
    The release with what members agree its files hold in place of what the scorer would
    have guessed from the title. A value is replaced only where the scorer has a guess and
    members measured something else, never filled in where the title says nothing, so a
    release with truth gains no points over one without for what both titles leave out.
    Only scoring reads it, never the hard filters. Returns the release itself when nothing differs.
    """
    raw = getattr(release, "raw_data", None)
    agreed = raw.get("mesh_truth") if isinstance(raw, dict) else None
    if not isinstance(agreed, dict):
        return release
    from app.services.release_language import MULTI_LANGUAGE, detectLanguage

    title = release.title or ""
    parsed = release_vocab.parseVideoTitle(title)
    changes: Dict[str, Any] = {}
    resolution = agreed.get("res")
    guess = release.quality or parsed["quality"]
    if isinstance(resolution, str) and guess and guess != resolution:
        changes["quality"] = resolution
    codec = agreed.get("codec")
    if codec in CODEC_WORDS and release.codec and CODEC_FAMILY.get(release.codec.lower()) != codec:
        profileCodecs = profile.get_codecs_for_type(mediaType) if profile and mediaType else []
        changes["codec"] = _codecWord(codec, profileCodecs or [])
    hdr = HDR_WORDS.get(agreed.get("hdr"))
    guess = release.hdr or parsed["hdr"]
    if hdr and guess and hdr != guess:
        changes["hdr"] = hdr
    channels = channelWord(agreed.get("channels"))
    guess = release.audio_channels or parsed["audio_channels"]
    if channels and guess and channels != guess and not (guess == "Atmos" and channels in ("7.1", "5.1")):
        changes["audio_channels"] = channels
    codecs = set(agreed.get("audio_codecs") or [])
    if codecs and release.audio and not (AUDIO_FAMILY.get(release.audio, set()) & codecs):
        best = next((c for c in AUDIO_PREFERENCE if c in codecs), None)
        if best:
            changes["audio"] = AUDIO_WORDS[best]
    languages = list(agreed.get("audio_languages") or [])
    guess = release.language or detectLanguage(title)
    if languages and guess:
        if guess == MULTI_LANGUAGE:
            if len(languages) == 1:
                changes["language"] = languages[0]
        elif guess not in languages:
            changes["language"] = _bestLanguage(languages, getattr(profile, "languages", None))
    return dataclasses.replace(release, **changes) if changes else release


def searchHint(agreed: Optional[Dict[str, Any]], title: Optional[str]) -> Optional[Dict[str, Any]]:
    """The "Mesh verified" text and the mismatch warnings manual search shows for one release."""
    if not agreed:
        return None
    from app.services.release_language import MULTI_LANGUAGE, detectLanguage

    title = title or ""
    parsed = release_vocab.parseVideoTitle(title)
    parts: List[str] = []
    if agreed.get("res"):
        parts.append(agreed["res"])
    if agreed.get("codec"):
        parts.append(CODEC_LABELS.get(agreed["codec"], agreed["codec"]))
    if agreed.get("depth") in (10, 12):
        parts.append(f"{agreed['depth']} bit")
    if agreed.get("hdr") and agreed["hdr"] != "sdr":
        parts.append(HDR_WORDS[agreed["hdr"]])
    languages = list(agreed.get("audio_languages") or [])
    if languages:
        parts.append(f"{_languageList(languages)} audio")
    subs = list(agreed.get("subs") or [])
    if subs:
        parts.append(f"{_languageList(subs)} subtitles")

    mismatches: List[str] = []
    claimed = parsed["quality"]
    if claimed and agreed.get("res") and claimed != agreed["res"]:
        mismatches.append(f"Title says {claimed}, members measured {agreed['res']}")
    claimedHdr = parsed["hdr"]
    if claimedHdr and claimedHdr != "SDR" and agreed.get("hdr") == "sdr":
        mismatches.append(f"Title says {claimedHdr}, members measured SDR")
    if languages:
        language = detectLanguage(title)
        if language == MULTI_LANGUAGE and len(languages) == 1:
            mismatches.append(f"Title says multi language, members found {languageName(languages[0])} audio only")
        elif language and language != MULTI_LANGUAGE and language not in languages:
            mismatches.append(f"No {languageName(language)} audio, members found {_languageList(languages)}")
    if not parts and not mismatches:
        return None
    return {
        "verified": ", ".join(parts) or None,
        "mismatches": mismatches,
        "members": agreed.get("members", 0),
    }
