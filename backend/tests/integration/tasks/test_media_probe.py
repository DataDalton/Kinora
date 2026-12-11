"""Probe rows, keyframes and playable files for real media written by ffmpeg in a temporary folder.

The samples are an H.264 MP4 movie with two audio tracks, an embedded subtitle track and a
sidecar .en.forced.srt, an HEVC MKV used as a show episode and an anime episode, and a FLAC
track with cover art.
"""

import os
import shutil
import subprocess

import pytest

from app.services import media_files
from app.tasks import media_probe
from tests.integration.api.librarySupport import insertRow

SRT = "1\n00:00:00,000 --> 00:00:01,000\nHello\n\n2\n00:00:02,000 --> 00:00:03,000\nAgain\n"


def ffmpeg(*arguments: str) -> None:
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *arguments], check=True)


@pytest.fixture(scope="module")
def samples(tmp_path_factory):
    base = tmp_path_factory.mktemp("probe-samples")
    movieDir = base / "Movie (2020)"
    showDir = base / "Show" / "Season 01"
    animeDir = base / "Anime" / "Season 01"
    albumDir = base / "Artist" / "Album"
    for folder in (movieDir, showDir, animeDir, albumDir):
        folder.mkdir(parents=True)
    subtitle = base / "subs.srt"
    subtitle.write_text(SRT, encoding="utf-8")

    movie = movieDir / "Movie (2020).mp4"
    ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=24:duration=6"),
        *("-f", "lavfi", "-i", "sine=f=440:duration=6", "-f", "lavfi", "-i", "sine=f=660:duration=6"),
        *("-i", str(subtitle), "-map", "0", "-map", "1", "-map", "2", "-map", "3"),
        *("-c:v", "libx264", "-preset", "ultrafast", "-g", "48", "-keyint_min", "48", "-sc_threshold", "0"),
        *("-c:a", "aac", "-c:s", "mov_text"),
        *("-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=fre", "-metadata:s:s:0", "language=eng"),
        *("-disposition:a:0", "default", "-disposition:a:1", "0"),
        str(movie),
    )
    sidecar = movieDir / "Movie (2020).en.forced.srt"
    sidecar.write_text(SRT, encoding="utf-8")

    episode = showDir / "Show S01E01.mkv"
    ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=24:duration=6", "-f", "lavfi", "-i", "sine=duration=6"),
        *("-c:v", "libx265", "-x265-params", "log-level=error:keyint=48:min-keyint=48:scenecut=0"),
        *("-pix_fmt", "yuv420p", "-c:a", "aac"),
        str(episode),
    )
    animeEpisode = animeDir / "Anime S01E01.mkv"
    shutil.copy(episode, animeEpisode)

    cover = base / "cover.png"
    ffmpeg("-f", "lavfi", "-i", "color=c=red:s=64x64", "-frames:v", "1", str(cover))
    track = albumDir / "01 - Song.flac"
    ffmpeg(
        *("-f", "lavfi", "-i", "sine=duration=2", "-i", str(cover)),
        *("-map", "0", "-map", "1", "-c:a", "flac", "-c:v", "copy", "-disposition:v", "attached_pic"),
        str(track),
    )
    yield {
        "base": str(base),
        "movie": str(movie),
        "sidecar": str(sidecar),
        "episode": str(episode),
        "animeEpisode": str(animeEpisode),
        "track": str(track),
    }
    shutil.rmtree(base, ignore_errors=True)


@pytest.fixture
async def library(pool, samples):
    """Library rows pointing at the samples. Removes them and their media_files rows after."""
    movieId = await insertRow(
        pool,
        "movies",
        title="Probe Movie",
        status="completed",
        monitored=True,
        has_file=True,
        file_path=samples["movie"],
    )
    showId = await insertRow(pool, "shows", title="Probe Show", status="completed", monitored=True)
    episodeId = await insertRow(
        pool,
        "episodes",
        show_id=showId,
        season_number=1,
        episode_number=1,
        monitored=True,
        has_file=True,
        file_path=samples["episode"],
    )
    animeId = await insertRow(pool, "anime", title="Probe Anime", status="completed", monitored=True, has_file=True)
    animeEpisodeId = await insertRow(
        pool,
        "anime_episodes",
        anime_id=animeId,
        season_number=1,
        episode_number=1,
        monitored=True,
        has_file=True,
        file_path=samples["animeEpisode"],
    )
    albumId = await insertRow(pool, "albums", title="Probe Album", status="downloaded", monitored=True, has_file=True)
    trackId = await insertRow(
        pool, "tracks", title="Song", has_file=True, album_id=albumId, file_path=samples["track"]
    )
    yield {
        "movie": movieId,
        "show": showId,
        "episode": episodeId,
        "anime": animeId,
        "animeEpisode": animeEpisodeId,
        "album": albumId,
        "track": trackId,
    }
    await pool.execute("DELETE FROM media_files WHERE file_path LIKE $1", samples["base"] + "%")
    await pool.execute("DELETE FROM tracks WHERE id = $1", trackId)
    await pool.execute("DELETE FROM albums WHERE id = $1", albumId)
    await pool.execute("DELETE FROM anime_episodes WHERE id = $1", animeEpisodeId)
    await pool.execute("DELETE FROM anime WHERE id = $1", animeId)
    await pool.execute("DELETE FROM episodes WHERE id = $1", episodeId)
    await pool.execute("DELETE FROM shows WHERE id = $1", showId)
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


def streamsOf(row, kind):
    return [stream for stream in row["streams"] if stream["type"] == kind]


async def test_movie_row_holds_every_stream_and_the_sidecar(conn, library, samples):
    [row] = await media_files.playableFiles(conn, "movie", library["movie"])
    assert (row["media_type"], row["media_id"], row["file_path"]) == ("movie", library["movie"], samples["movie"])
    assert row["probe_version"] == media_files.PROBE_VERSION and row["probed_at"] is not None
    assert row["duration_seconds"] == pytest.approx(6.0, abs=0.2)
    assert row["video_fps"] == pytest.approx(24.0)
    assert row["bit_rate"] > 0 and row["hdr_type"] == "SDR" and row["hdr"] is False
    assert row["codec"] == "H264" and row["resolution"] == "320x240"

    [video] = streamsOf(row, "video")
    assert (video["codec"], video["width"], video["height"]) == ("h264", 320, 240)
    first, second = streamsOf(row, "audio")
    assert (first["language"], first["default"]) == ("en", True)
    assert (second["language"], second["default"]) == ("fr", False)
    embedded, external = streamsOf(row, "subtitle")
    assert (embedded["codec"], embedded["language"], embedded["external"]) == ("mov_text", "en", False)
    assert external["external"] is True and external["path"] == samples["sidecar"] and external["index"] is None
    assert (external["language"], external["forced"], external["codec"]) == ("en", True, "subrip")


async def test_episode_rows_belong_to_their_series(conn, library, samples):
    [episode] = await media_files.playableFiles(conn, "episode", library["episode"])
    assert (episode["media_type"], episode["media_id"]) == ("show", library["show"])
    assert episode["codec"] == "HEVC" and streamsOf(episode, "video")[0]["codec"] == "hevc"

    [anime] = await media_files.playableFiles(conn, "anime_episode", library["animeEpisode"])
    assert (anime["media_type"], anime["media_id"]) == ("anime", library["anime"])


async def test_track_rows_belong_to_their_album_and_have_no_video(conn, library, samples):
    [track] = await media_files.playableFiles(conn, "track", library["track"])
    assert (track["media_type"], track["media_id"]) == ("album", library["album"])
    assert [stream["type"] for stream in track["streams"]] == ["audio", "attachment"]
    assert track["hdr_type"] is None and track["video_fps"] is None
    assert track["audio_codec"] == "FLAC" and track["duration_seconds"] == pytest.approx(2.0, abs=0.1)

    result = await media_files.probeStoredFile(conn, samples["track"])
    assert result["status"] == "probed"
    assert await media_files.keyframesFor(conn, track["id"]) is None


async def test_unknown_or_fileless_items_have_no_playable_files(conn, library, pool):
    with pytest.raises(ValueError):
        await media_files.playableFiles(conn, "album", library["album"])
    emptyMovie = await insertRow(pool, "movies", title="No File", status="wanted", monitored=True, has_file=False)
    try:
        assert await media_files.playableFiles(conn, "movie", emptyMovie) == []
        assert await media_files.playableFiles(conn, "episode", 0) == []
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", emptyMovie)


async def test_keyframes_match_a_full_packet_read(conn, library, samples):
    for mediaType, key, path in (("movie", "movie", samples["movie"]), ("episode", "episode", samples["episode"])):
        [row] = await media_files.playableFiles(conn, mediaType, library[key])
        assert await media_files.keyframesFor(conn, row["id"]) is None
        result = await media_files.probeStoredFile(conn, path)
        assert result["status"] == "keyframes", result
        stored = await media_files.keyframesFor(conn, row["id"])
        assert stored == await media_files._packetKeyframes(path)
        assert stored[0] == pytest.approx(0.0, abs=0.1) and len(stored) == 3
        assert (await media_files.probeStoredFile(conn, path))["status"] == "current"


async def test_matroska_cues_give_the_same_keyframes_as_the_packets(samples):
    from app.services import matroska_cues

    cues = matroska_cues.keyframeTimes(samples["episode"])
    assert cues == await media_files._packetKeyframes(samples["episode"])


async def test_rows_from_an_older_probe_are_probed_again_when_played(conn, library, samples):
    [row] = await media_files.playableFiles(conn, "movie", library["movie"])
    await conn.execute(
        "UPDATE media_files SET probe_version = NULL, streams = NULL, chapters = NULL WHERE id = $1", row["id"]
    )
    [again] = await media_files.playableFiles(conn, "movie", library["movie"])
    assert again["id"] == row["id"] and again["probe_version"] == media_files.PROBE_VERSION
    assert len(streamsOf(again, "audio")) == 2


async def test_sidecars_added_after_the_probe_are_listed_when_played(conn, library, samples):
    await media_files.playableFiles(conn, "movie", library["movie"])
    later = os.path.join(os.path.dirname(samples["movie"]), "Movie (2020).eng.sdh.srt")
    with open(later, "w", encoding="utf-8") as handle:
        handle.write(SRT)
    try:
        [row] = await media_files.playableFiles(conn, "movie", library["movie"])
        sdh = [s for s in streamsOf(row, "subtitle") if s.get("path") == later]
        assert sdh and sdh[0]["hearingImpaired"] is True and sdh[0]["language"] == "en"
        stored = await conn.fetchval("SELECT streams FROM media_files WHERE id = $1", row["id"])
        assert any(stream.get("path") == later for stream in stored)
    finally:
        os.remove(later)


async def test_a_replaced_file_loses_its_keyframes(conn, library, samples):
    [row] = await media_files.playableFiles(conn, "episode", library["episode"])
    await media_files.probeStoredFile(conn, samples["episode"])
    attrs = await media_files.probeAndStore(conn, "show", library["show"], samples["episode"], False)
    assert attrs["has_keyframes"] is True
    await conn.execute("UPDATE media_files SET file_size = file_size + 1 WHERE id = $1", row["id"])
    replaced = await media_files.probeAndStore(conn, "show", library["show"], samples["episode"], False)
    assert replaced["has_keyframes"] is False


async def test_a_failed_keyframe_read_is_recorded_and_retried_later(conn, library, samples, monkeypatch):
    [row] = await media_files.playableFiles(conn, "movie", library["movie"])

    async def failing(path):
        raise media_files.KeyframeProbeError("broken stream")

    monkeypatch.setattr(media_files, "readKeyframes", failing)
    result = await media_files.probeStoredFile(conn, samples["movie"])
    assert result["status"] == "keyframes_failed"
    stored = await conn.fetchrow(
        "SELECT keyframes, keyframes_error, keyframes_probed_at FROM media_files WHERE id = $1", row["id"]
    )
    assert stored["keyframes"] is None and stored["keyframes_error"] == "broken stream"
    assert stored["keyframes_probed_at"] is not None
    candidates = {c["id"] for c in await media_files.backfillCandidates(conn, 10_000)}
    assert row["id"] not in candidates

    await conn.execute(
        "UPDATE media_files SET keyframes_probed_at = NOW() - INTERVAL '2 days' WHERE id = $1", row["id"]
    )
    candidates = {c["id"] for c in await media_files.backfillCandidates(conn, 10_000)}
    assert row["id"] in candidates


async def test_backfill_probes_old_rows_and_reads_keyframes(conn, pool, library, samples):
    rows = []
    for mediaType, key in (("movie", "movie"), ("episode", "episode"), ("track", "track")):
        [row] = await media_files.playableFiles(conn, mediaType, library[key])
        rows.append(row)
    ids = [row["id"] for row in rows]
    await conn.execute("UPDATE media_files SET probe_version = NULL, probed_at = NULL WHERE id = ANY($1)", ids)
    candidates = {c["id"] for c in await media_files.backfillCandidates(conn, 10_000)}
    assert set(ids) <= candidates

    gone = await insertRow(
        pool, "media_files", media_type="movie", media_id=library["movie"], file_path=samples["base"] + "/gone.mkv"
    )
    result = await media_probe.backfillMediaProbes(batchSize=10_000)
    assert result["status"] == "ok", result

    stored = await conn.fetch(
        "SELECT id, probe_version, keyframes IS NOT NULL AS has_keyframes FROM media_files WHERE id = ANY($1) ORDER BY id",
        ids,
    )
    assert all(row["probe_version"] == media_files.PROBE_VERSION for row in stored)
    assert {row["id"]: row["has_keyframes"] for row in stored} == {ids[0]: True, ids[1]: True, ids[2]: False}
    missing = await conn.fetchrow("SELECT probed_at, keyframes_error FROM media_files WHERE id = $1", gone)
    assert missing["probed_at"] is not None and missing["keyframes_error"] == "File not found"
    candidates = {c["id"] for c in await media_files.backfillCandidates(conn, 10_000)}
    assert not (set(ids) | {gone}) & candidates


async def test_the_probe_task_creates_a_missing_row_for_its_owner(conn, library, samples):
    await conn.execute("DELETE FROM media_files WHERE file_path = $1", samples["episode"])
    skipped = await media_probe.probeMediaFile(samples["episode"])
    assert skipped["status"] == "skipped"
    result = await media_probe.probeMediaFile(samples["episode"], "show", library["show"])
    assert result["status"] == "keyframes"
    row = await conn.fetchrow("SELECT media_type, media_id FROM media_files WHERE file_path = $1", samples["episode"])
    assert (row["media_type"], row["media_id"]) == ("show", library["show"])


def test_queueing_a_probe_sends_the_task_at_low_priority(monkeypatch):
    sent = []
    monkeypatch.setattr(media_probe.probe_media_file, "apply_async", lambda **kwargs: sent.append(kwargs))
    media_files.queueFileProbe("/library/Movie/Movie.mkv", "movie", 5)
    media_files.queueFileProbe("/library/Movie/Movie.nfo", "movie", 5)
    media_files.queueFileProbe(None)
    assert sent == [
        {
            "args": ["/library/Movie/Movie.mkv", "movie", 5],
            "countdown": media_files.PROBE_DELAY_SECONDS,
            "priority": media_files.PROBE_TASK_PRIORITY,
        }
    ]


def test_a_queueing_failure_never_raises(monkeypatch):
    def broken(**kwargs):
        raise ConnectionError("broker down")

    monkeypatch.setattr(media_probe.probe_media_file, "apply_async", broken)
    media_files.queueFileProbe("/library/Movie/Movie.mkv", "movie", 5)
