"""Pure parts of the music library features: loudness parsing and ReplayGain, moods, key detection, smart
playlist rules, LRC and M3U parsing, radio scoring and soundtrack title matching."""

import math
from datetime import datetime

import pytest

from app.services import music_analysis, music_listening, music_lyrics, music_mixes, music_playlists, music_rules
from app.services import music_soundtracks
from app.services import music_features_worker as worker
from app.services.watch.rules import RuleError

EBUR128_OUTPUT = """
[Parsed_ebur128_0 @ 0x1] Summary:

  Integrated loudness:
    I:         -14.2 LUFS
    Threshold: -24.4 LUFS

  Loudness range:
    LRA:         6.3 LU
    Threshold: -34.3 LUFS

  True peak:
    Peak:       -0.4 dBFS
"""


def test_parse_ebur128_summary():
    assert music_analysis.parseEbur128(EBUR128_OUTPUT) == {"loudness": -14.2, "loudnessRange": 6.3, "truePeak": -0.4}


def test_parse_ebur128_silence_and_missing_summary():
    silent = EBUR128_OUTPUT.replace("-14.2 LUFS", "-70.0 LUFS").replace("-0.4 dBFS", "-inf dBFS")
    assert music_analysis.parseEbur128(silent) == {"loudness": -70.0, "loudnessRange": 6.3, "truePeak": None}
    assert music_analysis.parseEbur128("no summary here") == {
        "loudness": None,
        "loudnessRange": None,
        "truePeak": None,
    }


def test_replay_gain_from_loudness():
    assert music_analysis.gainFor(-14.2) == -3.8
    assert music_analysis.gainFor(-23.0) == 5.0
    assert music_analysis.gainFor(-70.0) is None
    assert music_analysis.gainFor(None) is None
    assert music_analysis.peakLinear(0.0) == 1.0
    assert music_analysis.peakLinear(-6.0) == pytest.approx(0.501187, abs=1e-6)


def test_album_loudness_is_the_energy_average():
    same = music_analysis.albumLoudness(
        [{"loudness": -10.0, "duration": 100, "peak": 0.5}, {"loudness": -10.0, "duration": 300, "peak": 0.9}]
    )
    assert same == {"loudness": -10.0, "gain": -8.0, "peak": 0.9, "trackCount": 2}
    mixed = music_analysis.albumLoudness(
        [{"loudness": -10.0, "duration": 100, "peak": None}, {"loudness": -20.0, "duration": 100, "peak": None}]
    )
    # The louder track dominates an energy average.
    assert mixed["loudness"] == round(10 * math.log10((10**-1 + 10**-2) / 2), 2)
    assert mixed["peak"] is None
    assert music_analysis.albumLoudness([{"loudness": None, "duration": 10}]) is None


def test_moods_from_values():
    assert music_analysis.moodsFor(80, 0.2, 0.3, "minor") == ["calm", "focus"]
    assert music_analysis.moodsFor(128, 0.8, 0.75, "major") == ["workout", "party"]
    assert music_analysis.moodsFor(None, None, None, None) == []
    assert "workout" not in music_analysis.moodsFor(90, 0.9, 0.2, "major")


def test_key_from_chroma_finds_major_and_minor_keys():
    for tonic in (0, 4, 9):
        chroma = [worker.MAJOR_PROFILE[(index - tonic) % 12] for index in range(12)]
        assert worker.keyFromChroma(chroma)["key"] == tonic
        assert worker.keyFromChroma(chroma)["mode"] == "major"
    minor = [worker.MINOR_PROFILE[(index - 9) % 12] for index in range(12)]
    assert worker.keyFromChroma(minor) == {"key": 9, "mode": "minor", "confidence": pytest.approx(0.5, abs=0.5)}
    assert worker.keyFromChroma([1.0] * 12) is None
    assert worker.keyFromChroma([1.0] * 5) is None


def test_feature_scores_stay_in_range():
    assert worker.tempoFit(120) == 1.0
    assert worker.tempoFit(45) == 0.0
    assert 0 < worker.tempoFit(70) < 1
    assert worker.tempoFit(None) == 0.0
    assert worker.beatRegularity([0.0, 0.5, 1.0, 1.5, 2.0]) == 1.0
    assert worker.beatRegularity([0.0, 0.2, 1.0, 1.1, 2.4]) < 0.5
    assert worker.beatRegularity([0.0, 0.5]) == 0.0
    for args in ((-60.0, 0.0, 0.0), (0.0, 20000.0, 50.0), (-20.0, 2000.0, 3.0)):
        assert 0.0 <= worker.energyScore(*args) <= 1.0
    assert worker.energyScore(-6.0, 3500.0, 5.0) > worker.energyScore(-35.0, 500.0, 0.5)
    assert worker.danceabilityScore(1.0, 1.0, 120) == 1.0
    assert worker.window(60) == (0.0, worker.WINDOW_SECONDS)
    start, length = worker.window(600)
    assert start == 300 - worker.WINDOW_SECONDS / 2 and length == worker.WINDOW_SECONDS


def test_gain_choice_by_mode_with_peak_limit():
    row = {"track_gain": -3.0, "track_peak": 0.5, "album_gain": 4.0, "album_peak": 0.9}
    assert music_listening.chosenGain("off", row) is None
    assert music_listening.chosenGain("track", row) == -3.0
    # Album gain of +4 dB would push a peak of 0.9 over full scale, so it stops at the peak headroom.
    assert music_listening.chosenGain("album", row) == round(-20 * math.log10(0.9), 2)
    assert music_listening.chosenGain("album", {"track_gain": 2.0, "track_peak": None, "album_gain": None}) == 2.0
    assert music_listening.keyName(9, "minor") == "A minor"
    assert music_listening.keyName(None, "minor") is None


# Smart playlist rules


def test_rules_validate_and_normalize():
    rules = music_rules.validateRules(
        {
            "match": "any",
            "conditions": [
                {"field": "genre", "op": "includes", "value": ["Rock", " rock ", "Jazz"]},
                {"field": "mood", "op": "includes", "value": "Calm"},
                {"field": "tempo", "op": "between", "value": [90, 120]},
                {"field": "lastPlayed", "op": "never"},
                {"field": "rating", "op": "unrated"},
            ],
        }
    )
    assert rules["match"] == "any"
    assert rules["conditions"][0]["value"] == ["Rock", "Jazz"]
    assert rules["conditions"][1]["value"] == ["calm"]
    assert rules["conditions"][3]["value"] is None


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {"conditions": []},
        {"conditions": [{"field": "colour", "op": "is", "value": 1}]},
        {"conditions": [{"field": "rating", "op": "gte", "value": 6}]},
        {"conditions": [{"field": "mood", "op": "includes", "value": ["sleepy"]}]},
        {"conditions": [{"field": "tempo", "op": "between", "value": [140, 90]}]},
        {"conditions": [{"field": "liked", "op": "is", "value": "yes"}]},
        {"match": "most", "conditions": [{"field": "liked", "op": "is", "value": True}]},
    ],
)
def test_rules_refuse_bad_input(raw):
    with pytest.raises(RuleError):
        music_rules.validateRules(raw)


def test_rules_compile_with_negation_and_parameters():
    rules = music_rules.validateRules(
        {
            "conditions": [
                {"field": "artist", "op": "excludes", "value": ["Someone"]},
                {"field": "liked", "op": "is", "value": False},
                {"field": "playCount", "op": "gte", "value": 3},
            ]
        }
    )
    params = []
    sql = music_rules.compileRules(rules, params, datetime(2026, 1, 1))
    assert sql.count("NOT (") == 2
    assert params == [["someone"], 3]
    assert music_rules.orderFor("random", "a'b; DROP") == "md5(t.id::text || 'abDROP'), t.id"
    assert all(music_rules.orderFor(sort, "x") for sort in music_rules.SORTS)


# Lyrics


def test_parse_lrc_with_offset_and_repeated_times():
    text = "[ar:Someone]\n[offset:+500]\n[00:01.00][00:10.50]Chorus\n[00:05.2]Verse <00:05.50>word\n\n[01:02:3]Late"
    assert music_lyrics.parseLrc(text) == [
        {"time": 0.5, "text": "Chorus"},
        {"time": 4.7, "text": "Verse word"},
        {"time": 10.0, "text": "Chorus"},
        {"time": 61.8, "text": "Late"},
    ]
    assert music_lyrics.hasTimestamps(text)
    assert not music_lyrics.hasTimestamps("Just words\nMore words")


def test_plain_lyrics_drop_header_tags():
    assert music_lyrics.plainLines("[ti:Song]\nFirst\n\nSecond") == [
        {"time": None, "text": "First"},
        {"time": None, "text": ""},
        {"time": None, "text": "Second"},
    ]


def test_lyrics_sidecar_in_any_case(tmp_path):
    track = tmp_path / "01 Song.flac"
    track.write_bytes(b"not audio")
    (tmp_path / "01 Song.LRC").write_text("[00:02.00]Hello", encoding="utf-8")
    assert music_lyrics.sidecarPath(str(track)) == str(tmp_path / "01 Song.LRC")
    assert music_lyrics.readLyrics(str(track)) == {
        "source": "sidecar",
        "synced": True,
        "lines": [{"time": 2.0, "text": "Hello"}],
    }
    assert music_lyrics.readLyrics(str(tmp_path / "missing.flac")) is None


# M3U


def test_parse_m3u_reads_extinf_and_skips_comments():
    text = "#EXTM3U\n#EXTINF:215,Artist One - First Song\n/music/a.flac\n# note\n\nrelative/b.mp3\n#EXTINF:-1,Lone Title\nC:\\Music\\c.flac\n"
    entries = music_playlists.parseM3u(text)
    assert [(entry.path, entry.artist, entry.title, entry.duration) for entry in entries] == [
        ("/music/a.flac", "Artist One", "First Song", 215),
        ("relative/b.mp3", None, None, None),
        ("C:\\Music\\c.flac", None, "Lone Title", None),
    ]
    assert entries[0].line == 3


def test_decode_playlist_falls_back_to_latin1():
    assert music_playlists.decodePlaylist("Café".encode("latin-1")) == "Café"
    assert music_playlists.decodePlaylist(b"\xef\xbb\xbfCaf\xc3\xa9") == "Café"
    assert music_playlists._fromFileName("/x/03 - Band - Tune.flac") == ("Band", "Tune")
    assert music_playlists._normalizedPath("file:///C:/Music/a%20b.flac") == "C:/Music/a b.flac"
    assert music_playlists.relativePath("/music/A/b.flac", ["/music"]) == "A/b.flac"
    assert music_playlists.relativePath("/other/b.flac", ["/music"]) == "/other/b.flac"


# Radio


def test_key_and_tempo_distances():
    assert music_mixes.keyDistance((0, "major"), (0, "major")) == 0
    assert music_mixes.keyDistance((0, "major"), (7, "major")) == pytest.approx(1 / 6)
    # A minor is the relative minor of C major.
    assert music_mixes.keyDistance((0, "major"), (9, "minor")) == pytest.approx(0.5 / 6)
    assert music_mixes.keyDistance((0, "major"), (6, "major")) == 1.0
    assert music_mixes.keyDistance(None, (0, "major")) is None
    assert music_mixes.tempoDistance(120, 60) == 0
    assert music_mixes.tempoDistance(120, 120) == 0
    assert music_mixes.tempoDistance(120, 90) > 0
    assert music_mixes.tempoDistance(None, 90) is None


def test_radio_score_prefers_similar_and_related():
    seed = {"tempo": 120, "energy": 0.8, "danceability": 0.7, "key": (0, "major"), "genres": {"rock"}}
    close = {"tempo": 122, "energy": 0.78, "danceability": 0.7, "key": (7, "major"), "genres": {"rock"}, "artist": "b"}
    far = {"tempo": 70, "energy": 0.1, "danceability": 0.1, "key": (6, "minor"), "genres": {"jazz"}, "artist": "c"}
    assert music_mixes.radioScore(seed, close, {"a"}, set()) > music_mixes.radioScore(seed, far, {"a"}, set())
    related = dict(far, artist="d")
    assert music_mixes.radioScore(seed, related, {"a"}, {"d"}) > music_mixes.radioScore(seed, far, {"a"}, {"d"})


def test_spread_artists_avoids_repeats():
    ranked = [{"id": index, "artist": "a" if index < 5 else "b"} for index in range(8)]
    picked = music_mixes.spreadArtists(ranked, 6, perArtist=3)
    artists = [entry["artist"] for entry in picked]
    assert artists.count("a") == 3
    assert all(first != second for first, second in zip(artists, artists[1:]))


def test_average_seed_and_day_seed():
    rows = [
        {"tempo": 100, "energy": 0.4, "danceability": None, "key": (0, "major"), "genres": {"rock"}},
        {"tempo": 140, "energy": None, "danceability": None, "key": (0, "major"), "genres": {"pop"}},
    ]
    seed = music_mixes.averageSeed(rows)
    assert seed["tempo"] == 120 and seed["energy"] == 0.4 and seed["danceability"] is None
    assert seed["genres"] == {"rock", "pop"} and seed["key"] == (0, "major")
    today = datetime(2026, 1, 2).date()
    assert music_mixes.daySeed(1, "x", today) == music_mixes.daySeed(1, "x", today)
    assert music_mixes.daySeed(1, "x", today) != music_mixes.daySeed(2, "x", today)
    assert music_mixes.autoDefinition("unknown", 1, datetime(2026, 1, 1), today) is None
    assert music_mixes.autoDefinition("daily-rock", 1, datetime(2026, 1, 1), today)[3] == "Rock Daily Mix"


# Soundtracks


@pytest.mark.parametrize(
    "title,base",
    [
        ("Inception (Original Motion Picture Soundtrack)", "Inception"),
        ("Stranger Things: Music from the Netflix Original Series", "Stranger Things"),
        ("Music From The Motion Picture Pulp Fiction", "Pulp Fiction"),
        ("Interstellar - Original Soundtrack", "Interstellar"),
        ("Dune OST", "Dune"),
        ("Arcane League of Legends (Soundtrack from the Animated Series)", "Arcane League of Legends"),
        ("Plain Album", "Plain Album"),
    ],
)
def test_soundtrack_base_titles(title, base):
    assert music_soundtracks.baseTitle(title) == base


def test_soundtrack_detection_and_matching():
    assert music_soundtracks.looksLikeSoundtrack("Dune (Original Score)")
    assert music_soundtracks.looksLikeSoundtrack("Dune", ["Films/Games"])
    assert not music_soundtracks.looksLikeSoundtrack("Ghost Stories", ["Pop"])
    assert music_soundtracks.foldTitle("The Amélie & Co.") == "amelie and co"
    movies = [{"id": 1, "year": 1984}, {"id": 2, "year": 2021}]
    assert music_soundtracks.pickMovie(2021, movies)["id"] == 2
    assert music_soundtracks.pickMovie(2010, movies) is None
    assert music_soundtracks.pickMovie(None, movies) is None
    assert music_soundtracks.pickMovie(None, movies[:1])["id"] == 1
    shows = [{"id": 5, "year": 2016, "lastYear": 2025}]
    assert music_soundtracks.pickShow(2019, shows)["id"] == 5
    assert music_soundtracks.pickShow(2030, shows) is None
