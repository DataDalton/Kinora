"""Release name parsing in release_vocab, through BaseIndexer.parse_quality and the module's own readers and tables."""

import pytest

from app.services import release_vocab as V
from app.services.indexers.base import BaseIndexer, TorrentRelease
from app.services.release_language import detectLanguage


class PlainIndexer(BaseIndexer):
    """The smallest indexer, used only for the parsing methods the base class carries."""

    async def search(self, *args, **kwargs):
        return []

    async def get_rss(self, *args, **kwargs):
        return []

    async def test_connection(self):
        return True


indexer = PlainIndexer()


def field(title, name):
    return indexer.parse_quality(title)[name]


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Movie.2010.DVDRip.XviD-GRP", None),
        ("Adventure.Time.S01E01.720p.WEB-DL", None),
        ("Movie.2019.HDRip.XviD", None),
        ("Movie.2021.2160p.WEB-DL.DV.HDR10.HEVC-GRP", "DV HDR"),
        ("Movie.2021.2160p.WEB-DL.DV.HEVC-GRP", "Dolby Vision"),
        ("Movie.2021.2160p.DoVi.HEVC", "Dolby Vision"),
        ("Movie.2021.2160p.HDR10+.HEVC", "HDR10+"),
        ("Movie.2021.2160p.HDR10Plus.HEVC", "HDR10+"),
        ("Movie.2021.2160p.HDR.HEVC", "HDR10"),
        ("Movie.2021.2160p.HLG.HEVC", "HLG"),
        ("Movie.2021.2160p.DV.HDR10+.HEVC", "DV HDR"),
    ],
)
def test_hdr_reads_whole_words(title, expected):
    assert field(title, "hdr") == expected


@pytest.mark.parametrize(
    "title, expected",
    [
        ("[SubsPlease] Frieren - 01 (1080p) [ABCD1234].mkv", "SubsPlease"),
        ("[Erai-raws] Show - 05 [1080p]", "Erai-raws"),
        ("Movie.2020.1080p.WEB-DL.x264-SPARKS", "SPARKS"),
        ("[ www.Torrenting.com ] - Movie.2020.1080p-GRP", "GRP"),
        ("Movie 2020 1080p [YTS]", "YTS"),
        ("Show - 01 [ABCD1234]", None),
    ],
)
def test_release_group(title, expected):
    assert V.releaseGroup(title) == expected


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Paddington.2014.1080p.BluRay.x264-GRP", None),
        ("Hidden.Figures.2016.1080p.BluRay.x264", None),
        ("The.Wedding.Singer.1998.1080p.WEB.h264", None),
        ("Movie.2020.1080p.WEB-DL.DD5.1.H.264-GRP", "AC3"),
        ("Movie 2020 1080p WEB-DL DD 5.1 H264", "AC3"),
        ("Movie.2020.720p.BluRay.AC3.x264", "AC3"),
        ("Movie.2020.1080p.WEB-DL.DDP5.1.H.264-GRP", "EAC3"),
        ("Movie.2020.1080p.WEB-DL.DD+5.1.H.264-GRP", "EAC3"),
        ("Movie.2020.1080p.WEB-DL.EAC3.5.1.x264", "EAC3"),
        ("Movie.2020.1080p.WEB-DL.E-AC-3.x264", "EAC3"),
        ("Movie.2020.2160p.WEB-DL.DDPA5.1.H.265-GRP", "EAC3"),
        ("[Group] Show - 01 [1080p][HEVC][OPUS]", "Opus"),
        ("Mr.Hollands.Opus.1995.1080p.BluRay.x264", None),
        ("Movie.1999.1080p.BluRay.Remux.AVC.LPCM.2.0", "PCM"),
        ("Movie.2019.2160p.UHD.BluRay.REMUX.TrueHD.Atmos.7.1.HEVC", "TrueHD"),
        ("Movie.2019.1080p.BluRay.DTS-HD.MA.5.1.x264", "DTS-HD MA"),
        ("Movie.2019.1080p.BluRay.DTS.x264", "DTS"),
        ("Shorts.2009.720p.BluRay.x264", None),
        ("Movie.2019.1080p.BluRay.FLAC2.0.x264", "FLAC"),
        ("Movie.2019.1080p.WEB.AAC2.0.H264", "AAC"),
    ],
)
def test_audio_codec(title, expected):
    assert field(title, "audio") == expected


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Movie.2020.REPACK.1080p.BluRay.x264", None),
        ("Movie.2001.Directors.Cut.1080p.BluRay.x264", "Director's Cut"),
        ("Movie.2003.EXTENDED.1080p.BluRay.x264", "Extended"),
        ("Movie.2021.IMAX.2160p.WEB-DL.x265", "IMAX"),
    ],
)
def test_edition(title, expected):
    assert field(title, "edition") == expected


def test_proper_and_repack_flags():
    assert V.isRepack("Movie.2020.REPACK.1080p.BluRay.x264") is True
    assert V.isProper("Movie.2020.PROPER.1080p.BluRay.x264") is True
    assert V.isProper("The.Proper.Way.2020.1080p") is False


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Show S07 1080p WEB-DL x264", None),
        ("Show S05 1080p WEB-DL x264", None),
        ("Movie.2019.2160p.BluRay.TrueHD.7.1.HEVC", "7.1"),
        ("Movie.2019.1080p.BluRay.DTS.5.1.x264", "5.1"),
        ("Movie.2020.1080p.WEB-DL.DD5.1.H.264-GRP", "5.1"),
        ("Movie.2019.1080p.WEB.AAC2.0.H264", "2.0"),
        ("Movie.2019.2160p.TrueHD.Atmos.7.1", "Atmos"),
        ("Show.S01E01.v1.0.1080p.WEB.x264", None),
        ("Movie.1950.1080p.BluRay.FLAC.1.0.x264", "Mono"),
        ("Movie.1950.1080p.BluRay.FLAC.Mono.x264", "Mono"),
        ("Movie.1990.720p.WEB.AAC.Stereo.x264", "2.0"),
        ("Movie.2020.1080p.WEB-DL.H.264.5.1", "5.1"),
    ],
)
def test_audio_channels(title, expected):
    assert field(title, "audio_channels") == expected


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Movie 2021 4K UHD HDR", "2160p"),
        ("Movie.2021.UHD.BluRay.x265", "2160p"),
        ("Movie.2021.8K.HEVC", "4320p"),
        ("Movie.2021.1080p.WEB", "1080p"),
        ("Movie.2001.576p.DVD", "576p"),
        ("4Kids.Show.S01E01.720p", "720p"),
    ],
)
def test_resolution_aliases(title, expected):
    assert field(title, "quality") == expected


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Movie.1999.1080p.BluRay.Remux.AVC.DTS-HD.MA", "H264"),
        ("Movie.2021.2160p.WEB-DL.HEVC", "HEVC"),
        ("Movie.2021.1080p.BluRay.x265-GRP", "x265"),
        ("Movie.2021.1080p.WEB-DL.H.265-GRP", "H265"),
        ("Movie.2021.1080p.WEB-DL.H.264-GRP", "H264"),
        ("Movie.2021.1080p.BluRay.x264-GRP", "x264"),
        ("Movie.2005.DVDRip.XviD-GRP", "XVID"),
        ("Movie.2005.DVDRip.DivX-GRP", "XVID"),
        ("Movie.2008.1080p.BluRay.Remux.VC-1.DTS", "VC1"),
        ("Movie.2008.1080i.BluRay.Remux.MPEG-2.DTS", "MPEG2"),
        ("Movie.2023.2160p.WEB-DL.AV1-GRP", "AV1"),
    ],
)
def test_codec_aliases(title, expected):
    assert field(title, "codec") == expected


@pytest.mark.parametrize(
    "fieldName, value, profileValues, expected",
    [
        ("codec", "HEVC", ["x265"], 0),
        ("codec", "x264", ["AV1", "H264"], 1),
        ("codec", "x264", ["x265"], None),
        ("hdr", "DV HDR", ["Dolby Vision"], 0),
        ("hdr", "DV HDR", ["HDR10"], 0),
        ("hdr", "Dolby Vision", ["HDR10"], None),
        ("quality", "1080p", ["2160p", "1080p"], 1),
        ("quality", "720p", ["2160p", "1080p"], None),
        ("codec", None, ["x265"], None),
        ("codec", "HEVC", [], None),
        ("codec", "HEVC", None, None),
    ],
)
def test_profile_position(fieldName, value, profileValues, expected):
    assert V.profilePosition(fieldName, value, profileValues) == expected


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Movie.2010.DVDRip.XviD-GRP", "DVD"),
        ("Movie.2010.720p.BRRip.x264", "BLURAY"),
        ("Movie.2010.1080p.BDRip.x264", "BLURAY"),
        ("Show.S01E01.1080p.WEB.h264-GRP", "WEB-DL"),
        ("Movie.2020.1080p.WEB-DL.x264", "WEB-DL"),
        ("Movie.2020.1080p.WEBRip.x264", "WEBRIP"),
        ("Movie.2020.2160p.BluRay.REMUX.HEVC", "REMUX"),
        ("Show.S01E01.720p.HDTV.x264", "HDTV"),
        ("Movie.2024.CAM.x264", "CAM"),
        ("Movie.2024.HDTS.x264", "TELESYNC"),
        ("Cameron.2020.1080p.WEB", "WEB-DL"),
        ("Movie.2024.DVDSCR.x264", "DVDSCR"),
    ],
)
def test_source(title, expected):
    assert field(title, "source") == expected


@pytest.mark.parametrize(
    "source, label", [("BLURAY", "BluRay"), ("WEBRIP", "WEBRip"), ("WEB-DL", "WEB-DL"), (None, "")]
)
def test_source_label(source, label):
    assert V.sourceLabel(source) == label


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Artist - Mixtape (2020) MP3 320", "MP3"),
        ("Artist - Paper Planes (2008) MP3", "MP3"),
        ("Artist - Waves (2019) FLAC", "FLAC"),
        ("Artist - Album (1999) [APE]", "APE"),
        ("Artist - Album (2015) [DSD64]", "DSD"),
        ("Artist - Album SACD FLAC 24-96", "FLAC"),
    ],
)
def test_music_format(title, expected):
    assert V.musicFormat(title) == expected


def test_music_lossless_flag():
    assert indexer.parse_music_quality("Artist - Album (1999) [APE]")["is_lossless"] is True
    assert indexer.parse_music_quality("Artist - Mixtape (2020) MP3 320")["is_lossless"] is False


@pytest.mark.parametrize(
    "title, hint, expected",
    [
        ("Movie.2020.1080p.WEB-DL.x264", None, "en"),
        ("[SubsPlease] Frieren - 01 (1080p)", "ja", "ja"),
        ("Film.2020.ROMANIAN.1080p.WEB-DL", None, "ro"),
        ("Film.2020.1080p.BULGARIAN.WEB-DL", None, "bg"),
        ("The.Italian.Job.2003.1080p.BluRay", None, "en"),
        ("Movie.2020.MULTi.1080p.WEB", None, "multi"),
        ("Movie.2020.German.DL.1080p.WEB", None, "multi"),
        ("Movie 2020 [FR] 1080p", None, "fr"),
    ],
)
def test_detect_language(title, hint, expected):
    assert (detectLanguage(title, hint) if hint else detectLanguage(title)) == expected


def test_nyaa_anime_fields():
    from app.services.indexers.nyaa import NyaaIndexer

    nyaa = NyaaIndexer()
    fields, details = nyaa._parse_anime_quality("[SubsPlease] Frieren - 01 (1080p) [ABCD1234].mkv")
    assert fields["language"] == "ja"
    assert fields["release_group"] == "SubsPlease"
    assert details["subtitle_type"] == "softsub"
    assert details["is_sub"] is True

    _, details = nyaa._parse_anime_quality("[Group] Show - 01 [Dual Audio][1080p]")
    assert details["subtitle_type"] == "dual_audio"

    fields, _ = nyaa._parse_anime_quality("[Group] Show - 01 [English Dub][1080p]")
    assert fields["language"] == "en"

    _, details = nyaa._parse_anime_quality("[Group] Show - 01 RAW [1080p]")
    assert details["subtitle_type"] == "raw"
    assert details["is_sub"] is False

    _, details = nyaa._parse_anime_quality("[Group] Drawing - 01 [1080p]")
    assert details["subtitle_type"] == "softsub"


def test_parsed_fields_fill_a_torrent_release():
    title = "Movie.2020.1080p.WEB-DL.DDP5.1.H.264-GRP"
    release = TorrentRelease(title=title, **indexer.parse_quality(title))
    assert release.audio == "EAC3"


def test_parse_video_title_matches_the_indexer_reader():
    title = "Movie.2021.2160p.WEB-DL.DV.HDR10.DDP5.1.Atmos.HEVC-GRP"
    parsed = V.parseVideoTitle(title)
    fromIndexer = indexer.parse_quality(title)
    for name in ("quality", "codec", "source", "audio", "hdr"):
        assert parsed[name] == fromIndexer[name], name


def test_profile_options_lists():
    options = V.PROFILE_OPTIONS
    assert options["resolutions"] == list(V.RESOLUTION_VALUES)
    assert options["sources"] == list(V.SOURCE_VALUES)
    assert options["audio_codecs"] == list(V.AUDIO_VALUES)
    assert options["audio_channels"] == list(V.CHANNEL_VALUES)
    assert options["hdr_formats"] == list(V.HDR_VALUES)
    assert options["hdr_formats"][:2] == ["DV HDR", "Dolby Vision"]
    assert options["editions"] == list(V.EDITION_VALUES)
    assert "VP9" in options["codecs"]
    assert "EAC3" in options["audio_codecs"]
    assert "Mono" in options["audio_channels"]
    assert set(options["codecs"]) == set(V.CODEC_VALUES)


@pytest.mark.parametrize(
    "values, scores",
    [
        (V.CODEC_VALUES, V.CODEC_SCORES),
        (V.AUDIO_VALUES, V.AUDIO_SCORES),
        (V.HDR_VALUES, V.HDR_SCORES),
        (V.RESOLUTION_VALUES, V.RESOLUTION_SCORES),
        (V.SOURCE_VALUES, V.SOURCE_SCORES),
        (V.EDITION_VALUES, V.EDITION_SCORES),
    ],
)
def test_every_value_has_a_score(values, scores):
    missing = [value for value in values if value not in scores]
    assert not missing, f"values with no score: {missing}"


def test_codec_families_group_aliases():
    assert V.CODEC_FAMILIES["HEVC"] == V.CODEC_FAMILIES["x265"] == V.CODEC_FAMILIES["H265"]
    assert V.CODEC_FAMILIES["H264"] == V.CODEC_FAMILIES["x264"]
    assert V.CODEC_FAMILIES["HEVC"] != V.CODEC_FAMILIES["H264"]


@pytest.mark.parametrize(
    "name, word",
    [("hevc", "HEVC"), ("H265", "HEVC"), ("h264", "H264"), ("avc", "H264"), ("mpeg4", "XVID"), ("vp8", "vp8")],
)
def test_video_codec_word(name, word):
    assert V.videoCodecWord(name) == word


@pytest.mark.parametrize(
    "name, word",
    [("eac3", "EAC3"), ("pcm_s24le", "PCM"), ("PCM_S16LE", "PCM"), ("truehd", "TrueHD"), ("opus", "Opus"), ("x", "x")],
)
def test_audio_codec_word(name, word):
    assert V.audioCodecWord(name) == word


def test_codec_words_of_nothing_are_empty():
    assert V.videoCodecWord(None) == ""
    assert V.audioCodecWord(None) == ""


@pytest.mark.parametrize(
    "channels, word, layout",
    [
        (None, None, ""),
        (1, "Mono", "Mono"),
        (2, "2.0", "2.0"),
        (3, "2.0", "2.1"),
        (6, "5.1", "5.1"),
        (7, "5.1", "6.1"),
        (8, "7.1", "7.1"),
        (10, "7.1", "10.0"),
    ],
)
def test_channel_word_and_layout(channels, word, layout):
    assert V.channelWord(channels) == word
    assert V.channelLayout(channels) == layout


def test_ffprobe_maps_land_on_profile_words():
    assert set(V.FFPROBE_VIDEO_CODECS.values()) <= set(V.CODEC_VALUES)
    known = set(V.AUDIO_VALUES) | {"Vorbis", "MP2"}
    assert set(V.FFPROBE_AUDIO_CODECS.values()) <= known
