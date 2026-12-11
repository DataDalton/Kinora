"""Pure parts of the Discovery features: subtitle line parsing and track choice, catch-up arithmetic, filmography
parsing, picker filters and quote query handling."""

from datetime import date, timedelta

import pytest

from app.services.discovery import catchup, people, picker, quotes


def test_parse_cues_reads_subrip_webvtt_and_ass_as_plain_lines():
    srt = "1\n00:00:01,000 --> 00:00:02,500\n<i>Hello</i>\nthere\n\n2\n00:00:03,000 --> 00:00:04,000\n{\\an8}Up top\n"
    assert quotes.parseCues(srt) == [(1000, 2500, "Hello there"), (3000, 4000, "Up top")]
    vtt = "WEBVTT\n\n00:00:05.000 --> 00:00:06.000\n<b>Bold</b> words\n"
    assert quotes.parseCues(vtt) == [(5000, 6000, "Bold words")]
    ass = (
        "[Script Info]\nScriptType: v4.00+\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize\nStyle: Default,Arial,20\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:07.00,0:00:08.00,Default,,0,0,0,,{\\i1}Second{\\i0}\\Nline\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,First\n"
        "Comment: 0,0:00:03.00,0:00:04.00,Default,,0,0,0,,Hidden note\n"
    )
    assert quotes.parseCues(ass) == [(1000, 2000, "First"), (7000, 8000, "Second line")]
    assert quotes.parseCues("not a subtitle at all") == []


def test_decode_falls_back_from_utf8():
    assert quotes.decodeSubtitle("Café".encode("utf-8")) == "Café"
    assert quotes.decodeSubtitle("Café".encode("cp1252")) == "Café"


def test_clean_text_strips_markup_and_caps_length():
    assert quotes.cleanText("  <font color=red>Hi</font>\\N  {\\b1}you ") == "Hi you"
    assert len(quotes.cleanText("x" * 2000)) == quotes.MAX_CUE_LENGTH


def test_choose_tracks_keeps_one_text_track_per_language():
    streams = [
        {"index": 2, "type": "subtitle", "codec": "subrip", "language": "en", "hearingImpaired": True},
        {"index": 3, "type": "subtitle", "codec": "subrip", "language": "en"},
        {
            "index": None,
            "type": "subtitle",
            "external": True,
            "path": "/m/a.en.sdh.srt",
            "codec": "subrip",
            "language": "en",
            "hearingImpaired": True,
        },
        {"index": 4, "type": "subtitle", "codec": "ass", "language": "ja"},
        {"index": 5, "type": "subtitle", "codec": "subrip", "language": "es", "forced": True},
        {"index": 6, "type": "subtitle", "codec": "hdmv_pgs_subtitle", "language": "de"},
        {"index": 7, "type": "subtitle", "codec": "subrip"},
        {"index": 1, "type": "audio", "codec": "aac", "language": "en"},
    ]
    chosen = {(stream.get("language") or "und"): stream for stream in quotes.chooseTracks(streams)}
    assert set(chosen) == {"en", "ja", "und"}
    assert chosen["en"]["external"] is True
    assert chosen["ja"]["index"] == 4 and chosen["und"]["index"] == 7
    assert quotes.chooseTracks(None) == []


def test_has_text_subtitles_and_query_helpers():
    assert quotes.hasTextSubtitles([{"type": "subtitle", "codec": "SubRip"}])
    assert not quotes.hasTextSubtitles([{"type": "subtitle", "codec": "hdmv_pgs_subtitle"}])
    assert not quotes.hasTextSubtitles(None)
    assert quotes.normalizeQuery('  "I\'ll   be back"  ') == "I'll be back"
    assert quotes.formatTime(70500) == "1:10"
    assert quotes.formatTime(3_725_000) == "1:02:05"


def _episode(episodeId, season, number, airDate, hasFile=True):
    return {"id": episodeId, "season": season, "number": number, "air_date": airDate, "has_file": hasFile}


def test_catch_up_premiere_remaining_and_due_today():
    today = date(2026, 3, 1)
    episodes = [
        _episode(1, 1, 1, today - timedelta(days=100)),
        _episode(2, 1, 2, today - timedelta(days=90)),
        _episode(3, 0, 1, today - timedelta(days=80)),
        _episode(4, 2, 1, today - timedelta(days=50)),
        _episode(5, 2, 2, today - timedelta(days=40), hasFile=False),
        _episode(6, 3, 2, today + timedelta(days=14)),
        _episode(7, 3, 1, today + timedelta(days=7)),
        _episode(8, 0, 2, today + timedelta(days=3)),
    ]
    assert catchup.premiereOf(episodes, today) == {"date": today + timedelta(days=7), "season": 3, "number": 1}
    assert catchup.premiereOf(episodes[:5], today) is None
    progress = {2: {"watched": True}}
    remaining = catchup.remainingEpisodes(episodes, progress, today)
    assert [episode["id"] for episode in remaining] == [4, 5]
    assert catchup.airedCount(episodes, today) == 4
    assert catchup.airedCount(episodes, today + timedelta(days=7)) == 5
    assert catchup.dueToday(remaining=10, watchedToday=0, daysLeft=4) == 3
    assert catchup.dueToday(remaining=7, watchedToday=3, daysLeft=4) == 0
    assert catchup.dueToday(remaining=8, watchedToday=1, daysLeft=4) == 2
    assert catchup.dueToday(remaining=0, watchedToday=2, daysLeft=4) == 0
    assert catchup.dueBadge(1) == "1 episode today" and catchup.dueBadge(3) == "3 episodes today"


def test_tmdb_and_anilist_credits_are_merged_and_ordered():
    person = {
        "combined_credits": {
            "cast": [
                {"id": 1, "media_type": "movie", "title": "A", "character": "Hero", "popularity": 2},
                {"id": 2, "media_type": "tv", "name": "Show", "character": "", "episode_count": 1},
                {
                    "id": 3,
                    "media_type": "tv",
                    "name": "Long Show",
                    "character": "",
                    "episode_count": 30,
                    "popularity": 1,
                },
                {"id": 4, "media_type": "person", "name": "Ignored"},
            ],
            "crew": [
                {"id": 1, "media_type": "movie", "title": "A", "job": "Director"},
                {"id": 5, "media_type": "movie", "title": "B", "job": "Writer"},
                {"id": 6, "media_type": "movie", "title": "C", "job": "Director", "popularity": 5},
            ],
        }
    }
    credits = people.tmdbCredits(person)
    assert [(entry["mediaType"], entry["externalId"]) for entry in credits] == [
        ("movie", 6),
        ("movie", 1),
        ("show", 3),
    ]
    assert credits[1]["role"] == "Hero" and credits[0]["role"] == "Director"
    staff = {
        "characterMedia": {
            "edges": [
                {
                    "node": {
                        "id": 10,
                        "type": "ANIME",
                        "title": {"romaji": "Romaji", "english": None},
                        "popularity": 50,
                    },
                    "characters": [{"name": {"full": "Hero"}}],
                },
                {"node": {"id": 11, "type": "MANGA", "title": {"romaji": "Book"}}, "characters": []},
            ]
        },
        "staffMedia": {
            "edges": [{"node": {"id": 12, "type": "ANIME", "title": {"english": "Directed"}}, "staffRole": "Director"}]
        },
    }
    anime = people.anilistCredits(staff)
    assert [(entry["externalId"], entry["title"], entry["role"]) for entry in anime] == [
        (10, "Romaji", "Hero"),
        (12, "Directed", "Director"),
    ]


def test_picker_filter_checks_values_and_builds_sql():
    pickFilter = picker.buildFilter("movie", 90, " Comedy ", "light", ["Heist", "heist", " "], True, 7.5)
    assert pickFilter.types == ["movie"] and pickFilter.genre == "Comedy" and pickFilter.keywords == ["heist"]
    params = []
    sql = picker.filterCondition(pickFilter, 4)("movie", "m", params)
    assert "m.runtime <= $1::int" in sql and "name_keys(m.keywords) &&" in sql and "watch_progress" in sql
    assert params[0] == 90 and ["comedy"] in params and 4 in params
    assert picker.filterCondition(pickFilter, 4)("show", "s", []) == "FALSE"
    assert picker.filterCondition(picker.PickFilter(), 1)("anime", "a", []) == "TRUE"
    for arguments in (("music",), (None, 0), (None, None, None, "sleepy"), (None, None, None, None, None, False, 11)):
        with pytest.raises(picker.PickerError):
            picker.buildFilter(*arguments)
    with pytest.raises(picker.PickerError):
        picker.buildFilter(keywords=[f"k{index}" for index in range(picker.MAX_KEYWORDS + 1)])
    assert "episode_run_time" in picker.lengthSql("show", "s")


def test_quick_pick_rows_resolve_from_their_ids():
    assert picker.quickFilterOf("quick:short").maxMinutes == picker.SHORT_MINUTES
    assert picker.quickFilterOf("quick:unseen:Drama").genre == "Drama"
    assert picker.quickFilterOf("quick:unseen:") is None and picker.quickFilterOf("genre:Drama") is None
    assert picker.resolveQuickRow("quick:unseen:Action")[1] == "An Action Title You Have Not Seen"
    assert picker.resolveQuickRow("quick:other") is None


def test_recommendation_score_weighs_people_and_keywords_over_genres():
    from app.services.discovery import recommend

    seed = {
        "mediaType": "movie",
        "id": 1,
        "genres": ["action", "drama"],
        "keywords": ["heist"],
        "cast": [10, 11],
        "directors": [20],
        "collection": 99,
    }
    director = {"genres": [], "keywords": [], "top_cast": [], "directors": [{"id": 20}], "rating": 1.0}
    keyword = {"genres": ["Action"], "keywords": [{"name": "Heist"}], "top_cast": [], "directors": [], "rating": 9.0}
    genres = {"genres": ["Action", "Drama"], "keywords": [], "top_cast": [], "directors": [], "rating": 10.0}
    sequel = {"genres": [], "keywords": [], "top_cast": [{"id": 10}], "directors": [], "collection_id": 99}
    scores = {
        name: recommend.scoreOf(seed, row)
        for name, row in (("director", director), ("keyword", keyword), ("genres", genres), ("sequel", sequel))
    }
    assert scores["sequel"] > scores["director"] > scores["keyword"] > scores["genres"]
    assert recommend.scoreOf(seed, {"genres": None, "keywords": "x", "top_cast": None, "directors": None}) == 0
