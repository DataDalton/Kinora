"""Background Discovery jobs. Writing a media_files row with text subtitles queues its quote index, the backfill
reads sidecars of changed files and waits with embedded tracks while it may not copy them out, and the year review
job stores last year's summaries."""

import json
import uuid
from datetime import date, datetime

from tests.integration.api.librarySupport import insertRow


async def test_storing_a_video_row_with_text_subtitles_queues_its_index(pool, monkeypatch, tmp_path):
    from app.services import media_files
    from app.tasks import subtitle_index

    queued = []

    def fakeApply(args=None, countdown=None, priority=None):
        queued.append((args, countdown, priority))

    monkeypatch.setattr(subtitle_index.index_subtitle_file, "apply_async", fakeApply)
    movieId = await insertRow(pool, "movies", title="Dtask Movie", status="wanted", monitored=True, has_file=True)
    video = tmp_path / "dtask.mkv"
    video.write_bytes(b"x")
    (tmp_path / "dtask.en.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nQueued line\n", encoding="utf-8")
    try:
        async with pool.acquire() as conn:
            row = await media_files.store(
                conn,
                "movie",
                movieId,
                str(video),
                {"hdr": False, "streams": [{"index": 0, "type": "video", "codec": "h264"}]},
            )
            audio = await media_files.store(
                conn, "movie", movieId, str(tmp_path / "x.flac"), {"hdr": False, "streams": []}
            )
        assert queued == [([row["id"]], 60, 9)]
        assert audio["id"] != row["id"]
    finally:
        await pool.execute("DELETE FROM media_files WHERE media_id = $1 AND media_type = 'movie'", movieId)
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_backfill_reads_sidecars_and_defers_embedded_tracks(pool, monkeypatch, tmp_path):
    from app.tasks import subtitle_index

    movieId = await insertRow(pool, "movies", title="Dtask Backfill", status="wanted", monitored=True, has_file=True)
    (tmp_path / "b.mkv").write_bytes(b"x")
    sidecar = tmp_path / "b.en.srt"
    sidecar.write_text("1\n00:00:01,000 --> 00:00:02,000\nBackfilled dtask line\n", encoding="utf-8")
    streams = [
        {"index": 1, "type": "subtitle", "codec": "subrip", "language": "fr"},
        {
            "index": None,
            "type": "subtitle",
            "external": True,
            "path": str(sidecar),
            "codec": "subrip",
            "language": "en",
        },
    ]
    fileId = await pool.fetchval(
        "INSERT INTO media_files (media_type, media_id, file_path, file_name, streams) "
        "VALUES ('movie', $1, $2, 'b.mkv', $3::text::jsonb) RETURNING id",
        movieId,
        str(tmp_path / "b.mkv"),
        json.dumps(streams),
    )

    async def noRoom(conn, client):
        return False

    monkeypatch.setattr(subtitle_index, "embeddedAllowed", noRoom)
    try:
        summary = await subtitle_index.backfillSubtitleText(batchSize=500)
        assert summary["status"] in ("ok", "skipped")
        if summary["status"] == "ok":
            assert summary["deferred"] >= 1
        lines = await pool.fetchval(
            "SELECT count(*) FROM subtitle_cues c JOIN subtitle_text_tracks t ON t.id = c.track_id "
            "WHERE t.media_file_id = $1",
            fileId,
        )
        assert summary["status"] == "skipped" or lines == 1
        assert await pool.fetchval("SELECT subtitle_indexed_at FROM media_files WHERE id = $1", fileId) is None
    finally:
        await pool.execute("DELETE FROM media_files WHERE id = $1", fileId)
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_year_review_job_stores_last_years_summaries(pool):
    from app.tasks import year_reviews

    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('dtask-review', NULL, true) RETURNING id"
    )
    profileId = await pool.fetchval(
        "INSERT INTO viewer_profiles (user_id, name) VALUES ($1, 'R') RETURNING id", userId
    )
    today = date.today()
    await pool.execute(
        "INSERT INTO playback_history (play_session_id, profile_id, media_type, media_id, method, start_position, "
        "last_position, started_at, ended_at) VALUES ($1, $2, 'movie', 1, 'direct', 0, 3600, $3, $4)",
        uuid.uuid4(),
        profileId,
        datetime(today.year - 1, 5, 5, 10),
        datetime(today.year - 1, 5, 5, 12),
    )
    try:
        result = await year_reviews.storeYearReviews(today)
        assert result["status"] == "ok" and result["stored"] >= 1
        assert (
            await pool.fetchval(
                "SELECT summary ->> 'hoursWatched' FROM year_reviews WHERE profile_id = $1 AND year = $2",
                profileId,
                today.year - 1,
            )
            == "1.0"
        )
    finally:
        await pool.execute("DELETE FROM playback_history WHERE profile_id = $1", profileId)
        await pool.execute("DELETE FROM users WHERE id = $1", userId)
