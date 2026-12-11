"""Media analysis parts that need no database or ffmpeg: chapter names, fingerprint matching, the
marker rules, the analysis switch, the room left by playback and the thumbnail plan."""

import random

import pytest

from app.services.ffmpeg_hardware import HardwareInfo
from app.services.background import governor
from app.services.media_analysis import blackframes, fingerprints, markers, matching, settings, thumbnails
from app.services.media_analysis.analyze import earlierEpisodes, nearestPeers, splitRegions
from app.services.media_analysis.store import FileInfo


def noisyCopy(items, rng, flips=3, share=0.6):
    """items with a few bits flipped in share of them, as audio cut at another offset looks."""
    copy = []
    for value in items:
        if rng.random() < share:
            for _ in range(rng.randint(1, flips)):
                value ^= 1 << rng.randrange(32)
        copy.append(value)
    return copy


def randomItems(rng, count):
    return [rng.getrandbits(32) for _ in range(count)]


# Chapters


@pytest.mark.parametrize(
    "title, kind",
    [
        ("Opening", "intro"),
        ("OP", "intro"),
        ("Opening Credits", "intro"),
        ("01 - Intro", "intro"),
        ("Chapter 2: Opening", "intro"),
        ("Title Sequence", "intro"),
        ("Previously On", "recap"),
        ("Recap", "recap"),
        ("Previously on Breaking Bad", "recap"),
        ("Ending", "credits"),
        ("ED", "credits"),
        ("End Credits", "credits"),
        ("Closing Credits", "credits"),
        ("Outro", "credits"),
        ("Preview", "preview"),
        ("Next Episode Preview", "preview"),
        ("Part A", None),
        ("Chapter 3", None),
        ("Prologue", None),
        ("The Opening Night", None),
        ("Endgame", None),
        (None, None),
    ],
)
def test_chapter_titles_name_marker_kinds(title, kind):
    assert markers.chapterKind(title) == kind


def test_chapter_markers_take_one_per_kind_and_run_to_the_next_chapter():
    chapters = [
        {"start": 0.0, "end": None, "title": "Prologue"},
        {"start": 60.0, "end": None, "title": "Opening"},
        {"start": 150.0, "end": 900.0, "title": "Part A"},
        {"start": 1300.0, "end": 1390.0, "title": "Ending"},
        {"start": 1390.0, "end": None, "title": "Preview"},
        {"start": 1395.0, "end": None, "title": "Opening"},
    ]
    found = markers.chapterMarkers(chapters, 1420.0)
    assert [(m.kind, m.start, m.end, m.source) for m in found] == [
        ("intro", 60.0, 150.0, "chapters"),
        ("credits", 1300.0, 1390.0, "chapters"),
        ("preview", 1390.0, 1395.0, "chapters"),
    ]
    assert all(m.confidence >= markers.OFFER_CONFIDENCE for m in found)


# Matching


def test_a_shared_stretch_is_found_at_its_alignment_despite_flipped_bits():
    rng = random.Random(3)
    shared = randomItems(rng, 400)
    a = randomItems(rng, 250) + shared + randomItems(rng, 300)
    b = randomItems(rng, 90) + noisyCopy(shared, rng) + randomItems(rng, 500)
    segment = matching.longestSharedSegment(a, b, fingerprints.secondsToItems(15))
    assert segment is not None
    assert abs(segment.startA - 250) <= 3 and abs(segment.endA - 650) <= 3
    assert abs(segment.startB - 90) <= 3 and abs(segment.endB - 490) <= 3
    assert segment.share > 0.9


def test_unrelated_fingerprints_share_nothing():
    rng = random.Random(5)
    assert matching.longestSharedSegment(randomItems(rng, 3000), randomItems(rng, 3000), 60) is None


def test_silence_and_held_tones_never_count_as_shared():
    held = [0x12345678] * 400 + [0x0F0F0F0F, 0x0F0F0F0E] * 200
    assert matching.longestSharedSegment(held, list(held), 60) is None


def test_several_clips_are_found_at_their_own_alignments():
    rng = random.Random(8)
    source = randomItems(rng, 2000)
    clips = [source[300:340], source[900:950], source[1500:1530]]
    a = randomItems(rng, 50) + clips[0] + randomItems(rng, 20) + clips[1] + randomItems(rng, 15) + clips[2]
    alignments = matching.candidateAlignments(a, source, 24)
    found = matching.sharedSegments(a, source, 20, alignments=alignments)
    assert sorted((s.startB, s.endB) for s in found) == [(300, 340), (900, 950), (1500, 1530)]


# Markers from peers


def episode(rng, shared, before, after):
    return randomItems(rng, before) + noisyCopy(shared, rng) + randomItems(rng, after)


def test_the_intro_is_where_most_peers_agree():
    rng = random.Random(11)
    theme = randomItems(rng, fingerprints.secondsToItems(45))
    own = episode(rng, theme, fingerprints.secondsToItems(30), 1500)
    peers = [episode(rng, theme, fingerprints.secondsToItems(s), 1500) for s in (12, 50, 70)]
    peers.append(randomItems(rng, 2000))
    intro = markers.introFromPeers(own, peers)
    assert intro is not None and intro.kind == "intro" and intro.source == "fingerprint"
    assert abs(intro.start - 30 - markers.FINGERPRINT_START_LAG) < 1.0
    assert abs(intro.end - 75 - markers.FINGERPRINT_END_LAG) < 1.0
    assert intro.confidence >= 0.9


def test_an_intro_one_peer_shares_is_offered_with_less_confidence():
    rng = random.Random(12)
    theme = randomItems(rng, fingerprints.secondsToItems(40))
    own = episode(rng, theme, 100, 1000)
    one = markers.introFromPeers(own, [episode(rng, theme, 300, 900)])
    assert one is not None and markers.OFFER_CONFIDENCE <= one.confidence < 0.8
    lonely = markers.introFromPeers(own, [episode(rng, theme, 300, 900)] + [randomItems(rng, 1500)] * 3)
    assert lonely is not None and lonely.confidence < markers.OFFER_CONFIDENCE


def test_a_shared_stretch_too_short_or_too_long_is_no_intro():
    rng = random.Random(13)
    short = randomItems(rng, fingerprints.secondsToItems(8))
    assert markers.introFromPeers(episode(rng, short, 100, 900), [episode(rng, short, 200, 900)]) is None
    long = randomItems(rng, fingerprints.secondsToItems(260))
    assert markers.introFromPeers(episode(rng, long, 100, 300), [episode(rng, long, 50, 300)]) is None


def test_credits_near_the_end_run_to_the_end():
    rng = random.Random(14)
    song = randomItems(rng, fingerprints.secondsToItems(80))
    closing = randomItems(rng, 600) + noisyCopy(song, rng) + randomItems(rng, 20)
    peers = [randomItems(rng, 300) + noisyCopy(song, rng) + randomItems(rng, 150) for _ in range(3)]
    duration = 1500.0 + fingerprints.itemsToSeconds(len(closing))
    credits = markers.creditsFromPeers(closing, 1500.0, peers, duration)
    assert credits is not None
    assert abs(credits.start - (1500.0 + fingerprints.itemsToSeconds(600))) < 1.5
    assert credits.end == duration


def test_a_recap_is_a_group_of_clips_from_earlier_episodes_outside_the_intro():
    rng = random.Random(15)
    earlier = randomItems(rng, 5000)
    theme = earlier[100:500]
    clipSeconds = fingerprints.secondsToItems(5)
    opening = (
        randomItems(rng, 40)
        + noisyCopy(earlier[2000 : 2000 + clipSeconds], rng)
        + randomItems(rng, 10)
        + noisyCopy(earlier[3000 : 3000 + clipSeconds], rng)
        + randomItems(rng, 8)
        + noisyCopy(earlier[4100 : 4100 + clipSeconds], rng)
        + randomItems(rng, 200)
        + noisyCopy(theme, rng)
        + randomItems(rng, 600)
    )
    introStart = fingerprints.itemsToSeconds(40 + 3 * clipSeconds + 18 + 200)
    intro = markers.Marker("intro", introStart, introStart + fingerprints.itemsToSeconds(400), 0.9, "fingerprint")
    recap = markers.recapFromEarlier(opening, [earlier], intro)
    assert recap is not None and recap.kind == "recap"
    assert abs(recap.start - fingerprints.itemsToSeconds(40)) < 1.5
    assert abs(recap.end - fingerprints.itemsToSeconds(40 + 3 * clipSeconds + 18)) < 2.0
    assert recap.end <= intro.start
    assert markers.recapFromEarlier(randomItems(rng, 2000), [earlier], intro) is None


def test_a_recap_at_the_start_of_the_file_starts_at_zero():
    rng = random.Random(16)
    earlier = randomItems(rng, 3000)
    clip = fingerprints.secondsToItems(5)
    opening = (
        noisyCopy(earlier[1000 : 1000 + clip], rng)
        + noisyCopy(earlier[2000 : 2000 + clip], rng)
        + randomItems(rng, 600)
    )
    recap = markers.recapFromEarlier(opening, [earlier], None)
    assert recap is not None and recap.start == 0.0


def test_chance_matches_before_a_clip_do_not_pull_the_recap_start():
    rng = random.Random(17)
    earlier = randomItems(rng, 3000)
    clip = fingerprints.secondsToItems(5)
    lead = 40
    opening = (
        randomItems(rng, lead)
        + noisyCopy(earlier[1000 : 1000 + clip], rng)
        + noisyCopy(earlier[2000 : 2000 + clip], rng)
        + randomItems(rng, 600)
    )
    # Single items inside the first clip that match the earlier episode at the second clip's
    # alignment, the way unrelated audio sometimes does.
    shift = lead + clip - 2000
    for position in (lead + 3, lead + 20, lead + clip - 6):
        opening[position] = earlier[position - shift]
    recap = markers.recapFromEarlier(opening, [earlier], None)
    assert recap is not None
    assert abs(recap.start - fingerprints.itemsToSeconds(lead) - markers.FINGERPRINT_START_LAG) < 0.5


# Black frames


def test_credits_on_black_from_the_earliest_point_black_stays():
    blacks = [(500.0, 501.0), (1200.0, 1201.2), (1201.5, 1260.0), (1262.0, 1300.0)]
    credits = markers.creditsFromBlackFrames(blacks, [(1199.5, 1201.0)], 1300.0)
    assert (credits.start, credits.end, credits.source) == (1200.0, 1300.0, "blackframes")
    assert credits.confidence == markers.BLACK_CREDITS_WITH_SILENCE_CONFIDENCE
    withoutSilence = markers.creditsFromBlackFrames(blacks, [], 1300.0)
    assert withoutSilence.confidence == markers.BLACK_CREDITS_CONFIDENCE


def test_a_fade_with_silence_alone_is_stored_without_a_skip():
    blacks = [(900.0, 901.0), (1100.0, 1101.0), (1290.0, 1291.0)]
    silences = [(899.8, 901.2), (1099.9, 1100.6), (1289.0, 1292.0)]
    credits = markers.creditsFromBlackFrames(blacks, silences, 1300.0)
    assert credits.start == 1101.0 and credits.confidence < markers.OFFER_CONFIDENCE
    assert markers.creditsFromBlackFrames(blacks, [], 1300.0) is None


def test_ffmpeg_logs_give_black_and_silent_intervals_in_file_time():
    log = "\n".join(
        [
            "[blackdetect @ 0x1] black_start:1.5 black_end:3 black_duration:1.5",
            "[silencedetect @ 0x2] silence_start: 1.25",
            "[silencedetect @ 0x2] silence_end: 2.75 | silence_duration: 1.5",
            "[blackdetect @ 0x1] black_start:10 black_end:60 black_duration:50",
            "[silencedetect @ 0x2] silence_start: 59.5",
        ]
    )
    blacks, silences = blackframes.parseIntervals(log, 1000.0, 1061.0)
    assert blacks == [(1001.5, 1003.0), (1010.0, 1060.0)]
    assert silences == [(1001.25, 1002.75), (1059.5, 1061.0)]


# Combining and offering


def test_chapters_win_over_fingerprints_and_low_confidence_is_not_offered():
    chapter = markers.Marker("intro", 60.0, 150.0, 0.95, "chapters")
    printed = markers.Marker("intro", 58.0, 149.0, 0.8, "fingerprint")
    credits = markers.Marker("credits", 1300.0, 1400.0, 0.5, "blackframes")
    combined = markers.combine([chapter], [printed, credits, None])
    assert combined == [chapter, credits]
    offered = markers.offered([marker.toDict() for marker in combined])
    assert offered == [{"kind": "intro", "start": 60.0, "end": 150.0}]


# Regions and peers


def test_regions_cover_the_opening_and_closing_shares():
    items = list(range(fingerprints.secondsToItems(1500)))
    regions = splitRegions(items, 1500.0)
    assert len(regions["opening"]) == fingerprints.secondsToItems(markers.openingSeconds(1500.0))
    assert abs(regions["closingStart"] - (1500.0 - markers.closingSeconds(1500.0))) < fingerprints.ITEM_SECONDS
    assert regions["closing"][0] == fingerprints.secondsToItems(regions["closingStart"])


def fileInfo(fileId, episode):
    return FileInfo(fileId, f"/e{fileId}.mkv", "show", 1, 10, 1400.0, [], [], episode=episode)


def test_peers_are_the_nearest_episodes_and_earlier_ones_feed_the_recap():
    season = [fileInfo(index, float(index)) for index in range(1, 11)]
    own = season[5]
    assert [peer.episode for peer in nearestPeers(season, own)] == [5.0, 7.0, 4.0, 8.0]
    assert [peer.episode for peer in earlierEpisodes(season, own)] == [5.0, 4.0]
    assert earlierEpisodes(season, season[0]) == []


# Switch and room


@pytest.mark.parametrize(
    "value, stored", [("true", "true"), (" ON ", "true"), ("1", "true"), ("false", "false"), ("Off", "false")]
)
def test_analysis_switch(value, stored):
    assert settings.validateEnabled(value) == stored
    assert settings.isEnabled(stored) is (stored == "true")


@pytest.mark.parametrize("value", ["", "never", "1-7", "maybe"])
def test_analysis_switch_refuses_other_text(value):
    with pytest.raises(ValueError):
        settings.validateEnabled(value)


def test_a_missing_switch_means_on():
    assert settings.isEnabled(None)


@pytest.mark.parametrize(
    "load, limit, room",
    [
        (0, 2, True),
        (1, 2, False),
        (0, 1, True),
        (1, 1, False),
        (2, 4, True),
        (3, 4, False),
        (0, 0, True),
        (1, 0, False),
    ],
)
def test_analysis_pauses_one_conversion_below_the_limit(load, limit, room):
    assert governor.leavesRoom(load, limit) is room


# Thumbnails


def test_thumbnail_interval_and_tile_size():
    assert thumbnails.chooseInterval(240) == 2
    assert thumbnails.chooseInterval(24 * 60) == 5
    assert thumbnails.chooseInterval(2 * 3600) == 15
    assert thumbnails.chooseInterval(20 * 3600) == 60
    assert thumbnails.tileHeight(3840, 2160) == 180
    assert thumbnails.tileHeight(1920, 800) == 134
    assert thumbnails.tileHeight(None, None) == 180
    layout = thumbnails.layoutFor(24 * 60, 1920, 1080)
    assert thumbnails.expectedSheets(24 * 60, layout) == 3


def test_keyframe_only_decoding_needs_keyframes_within_an_interval():
    assert thumbnails.keyframesOnly([0, 2, 4, 6, 8, 10], 5)
    assert not thumbnails.keyframesOnly([0, 8, 16, 24], 5)
    assert not thumbnails.keyframesOnly([0, 2, 4, 30], 5)
    assert not thumbnails.keyframesOnly(None, 5)


def test_thumbnail_command_decodes_and_scales_on_the_gpu_when_it_can():
    layout = thumbnails.layoutFor(3600, 3840, 2160)
    gpu = HardwareInfo(kind="nvidia", device="0", decoders={"hevc", "h264"}, filters={"scale_cuda"})
    args = thumbnails.buildCommand(gpu, "/m/a.mkv", "/out", layout, {"codec": "hevc", "pixFmt": "yuv420p"}, True)
    text = " ".join(args)
    assert "-hwaccel cuda" in text and "-skip_frame:v nokey" in text
    vf = args[args.index("-vf") + 1]
    assert vf.startswith(f"fps=1/{layout.interval}:round=up,scale_cuda=")
    assert vf.endswith(f"scale=320:180:flags=bilinear,setsar=1,tile={thumbnails.COLUMNS}x{thumbnails.ROWS}")
    assert args[-1] == "/out/%d.webp"
    cpu = HardwareInfo(kind="cpu", decoders={"hevc"}, filters={"scale", "format"})
    cpuArgs = thumbnails.buildCommand(cpu, "/m/a.mkv", "/out", layout, {"codec": "hevc"}, False)
    assert "-hwaccel" not in cpuArgs and "-skip_frame:v" not in cpuArgs
    assert "scale_cuda" not in " ".join(cpuArgs)


def test_thumbnail_command_applies_the_dolby_vision_rpu_of_profile_5_only():
    from app.services import ffmpeg_hardware as fh

    layout = thumbnails.layoutFor(3600, 3840, 2160)
    withVulkan = HardwareInfo(
        kind="cpu",
        decoders={"hevc"},
        filters={"scale", "format", "zscale", "tonemap"},
        toneMapFilter="zscale+tonemap",
        dolbyVisionFilter=fh.DOLBY_VISION_SOFTWARE,
        vulkanDevice="0",
    )
    withoutVulkan = HardwareInfo(
        kind="cpu", decoders={"hevc"}, filters={"scale", "format", "zscale", "tonemap"}, toneMapFilter="zscale+tonemap"
    )
    profile5 = {"codec": "hevc", "pixFmt": "yuv420p10le", "hdrType": "DV", "dvProfile": 5, "dvCompatId": 0}
    profile81 = {**profile5, "dvProfile": 8, "dvCompatId": 1}
    hdr10 = {"codec": "hevc", "pixFmt": "yuv420p10le", "hdrType": "HDR10"}

    def chain(hw, video):
        args = thumbnails.buildCommand(hw, "/m/a.mkv", "/out", layout, video, False)
        return args, args[args.index("-vf") + 1]

    args, vf = chain(withVulkan, profile5)
    assert f"{fh.DOLBY_VISION_TAGS}," in vf and fh.DOLBY_VISION_TO_HDR10 in vf
    assert vf.index(fh.DOLBY_VISION_TO_HDR10) < vf.index("tonemap=")
    assert "vulkan=vk:0" in " ".join(args)
    for hw, video in ((withVulkan, profile81), (withVulkan, hdr10), (withoutVulkan, profile5)):
        args, vf = chain(hw, video)
        assert "libplacebo" not in vf and "vulkan" not in " ".join(args)
        assert "tonemap=" in vf
    assert fh.DOLBY_VISION_TAGS in chain(withoutVulkan, profile5)[1]
    assert fh.DOLBY_VISION_TAGS not in chain(withVulkan, hdr10)[1]


def test_the_thumbnail_key_follows_the_file_version():
    first = thumbnails.thumbnailKey(4, 1000, 123)
    assert first == thumbnails.thumbnailKey(4, 1000, 123)
    assert len({first, thumbnails.thumbnailKey(5, 1000, 123), thumbnails.thumbnailKey(4, 1001, 123)}) == 3
    assert thumbnails.thumbnailKey(4, 1000, 124) != first


def test_the_switch_is_a_known_setting_and_on_by_default():
    from app.api.v1.endpoints.settings import KNOWN_SETTINGS

    assert KNOWN_SETTINGS[settings.ENABLED_KEY]["value"] == "true"
    assert "media_analysis_hours" not in KNOWN_SETTINGS
