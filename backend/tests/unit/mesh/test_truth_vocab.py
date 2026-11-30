"""Mesh release truth on the shared release vocabulary, and the mesh constants taken from the shared tables."""

from app.services import file_types, release_vocab
from app.services.indexers.base import TorrentRelease
from app.services.indexers.names import BUILTIN_INDEXERS
from app.services.media_profile import MediaProfile
from app.services.mesh import records, rendezvous, seedhelp, truth
from app.services.mesh.subtitles import languageFromFileName as subtitleLanguage
from app.services.trackers import PUBLIC_TRACKERS


def release(title, **fields):
    parsed = release_vocab.parseVideoTitle(title)
    parsed.update(fields)
    return TorrentRelease(title=title, seeders=50, **parsed)


def profile(**fields):
    return MediaProfile(id=1, name="test", **fields)


def test_codec_words_follow_the_vocab_families():
    assert truth.CODEC_WORDS["hevc"] == ("HEVC", "x265", "H265")
    assert truth.CODEC_WORDS["mpeg4"] == ("XVID",)
    assert set(truth.VIDEO_CODECS.values()) <= set(truth.CODEC_WORDS)
    assert truth.CODEC_FAMILY["x264"] == "h264"
    assert truth.CODEC_LABELS["hevc"] == "HEVC"


def test_audio_and_hdr_words_are_vocab_values():
    assert truth.AUDIO_WORDS["opus"] == "Opus"
    assert truth.AUDIO_WORDS["eac3"] == "EAC3"
    assert set(truth.AUDIO_FAMILY) <= set(release_vocab.AUDIO_VALUES)
    assert set(truth.HDR_WORDS.values()) <= set(release_vocab.HDR_VALUES)


def test_shared_helpers():
    assert truth._claimedResolution("Movie 2021 4K HDR") == "2160p"
    assert truth.languageName("ta") == "Tamil"
    assert truth.normalizeLanguage("jpn") == "ja"
    assert truth.channelWord(6) == "5.1"


def test_search_hint_names_a_resolution_mismatch():
    hint = truth.searchHint(
        {"res": "1080p", "hdr": "sdr", "audio_languages": ["en"]}, "Movie.2021.2160p.DV.HDR10.HEVC"
    )
    assert hint is not None
    assert any("2160p" in message for message in hint["mismatches"])
    assert any("SDR" in message for message in hint["mismatches"])
    assert hint["verified"].startswith("1080p")


def test_search_hint_language_mismatches():
    hint = truth.searchHint({"audio_languages": ["ja"]}, "Movie.2021.1080p.WEB")
    assert hint["mismatches"] == ["No English audio, members found Japanese"]
    hint = truth.searchHint({"audio_languages": ["en"]}, "Movie.2021.MULTi.1080p.WEB")
    assert hint["mismatches"] == ["Title says multi language, members found English audio only"]
    assert truth.searchHint({}, "Movie") is None
    assert truth.searchHint(None, "Movie") is None


def test_search_hint_verified_text():
    agreed = {"res": "2160p", "codec": "hevc", "depth": 10, "hdr": "hdr10", "audio_languages": ["en", "fr"]}
    agreed["subs"] = ["en"]
    agreed["members"] = 3
    hint = truth.searchHint(agreed, "Movie.2021.2160p.HDR10.HEVC")
    assert hint["verified"] == "2160p, HEVC, 10 bit, HDR10, English and French audio, English subtitles"
    assert hint["mismatches"] == []
    assert hint["members"] == 3


def test_scoring_view_replaces_only_guessed_values():
    rel = release("Movie.2021.2160p.WEB-DL.DV.HDR10.HEVC-GRP")
    rel.raw_data = {"mesh_truth": {"res": "1080p", "hdr": "dv_hdr", "codec": "hevc"}}
    view = truth.scoringView(rel, profile(movie_codecs=["x265"]), "movie")
    assert view.quality == "1080p"
    assert view.hdr == "DV HDR"
    assert view.codec == "HEVC"


def test_scoring_view_uses_the_profile_codec_word():
    rel = release("Movie.2021.1080p.WEB-DL.x264-GRP")
    rel.raw_data = {"mesh_truth": {"codec": "hevc"}}
    assert truth.scoringView(rel, profile(movie_codecs=["x265"]), "movie").codec == "x265"


def test_scoring_view_without_truth_is_the_release():
    rel = release("Movie.2021.1080p.WEB-DL.x264-GRP")
    assert truth.scoringView(rel) is rel
    rel.raw_data = {"mesh_truth": {"res": "1080p"}}
    assert truth.scoringView(rel) is rel


def test_scoring_view_audio_and_language():
    rel = release("Movie.2021.1080p.WEB-DL.DTS.x264-GRP", language="en")
    rel.raw_data = {"mesh_truth": {"audio_codecs": ["aac"], "audio_languages": ["fr"]}}
    view = truth.scoringView(rel)
    assert view.audio == "AAC"
    assert view.language == "fr"
    atmos = release("Movie.2021.2160p.TrueHD.Atmos.7.1.HEVC")
    atmos.raw_data = {"mesh_truth": {"channels": 8, "audio_codecs": ["truehd"]}}
    assert truth.scoringView(atmos) is atmos


def test_measured_fields():
    fields = truth.measuredFields(
        {"res": "2160p", "codec": "hevc", "hdr": "hdr10plus", "channels": 6, "audio_codecs": ["aac", "eac3"]},
        profile(movie_codecs=["H265"]),
        "movie",
    )
    assert fields == {"quality": "2160p", "codec": "H265", "hdr": "HDR10+", "audio_channels": "5.1", "audio": "EAC3"}


def test_mesh_subtitle_language():
    assert subtitleLanguage("Movie.Hindi.srt") == "hi"


def test_mesh_constants_share_the_tables():
    assert ".dsf" in seedhelp.MEDIA_EXTENSIONS
    assert seedhelp.MEDIA_EXTENSIONS == file_types.VIDEO_EXTENSIONS | file_types.AUDIO_EXTENSIONS
    assert rendezvous.DEFAULT_TRACKERS == PUBLIC_TRACKERS
    assert records.SEARCH_SITES == ("YTS", "1337x", "Nyaa", "ext.to")
    assert records.SEARCH_SITES == BUILTIN_INDEXERS
