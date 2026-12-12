"""New albums of the library's artists, with Deezer replaced by an in-memory answer."""

import pytest

from app.services.metadata.deezer import deezer_service
from app.tasks import music_monitor

DEEZER_ARTISTS = {9940001: True, 9940002: False}


@pytest.fixture
async def artists(pool, monkeypatch):
    async def albums(artistId, limit=100):
        return [
            {"id": artistId * 10 + 1, "title": f"Album of {artistId}", "release_date": "2024-01-01", "nb_tracks": 9}
        ]

    monkeypatch.setattr(deezer_service, "get_artist_albums", albums)

    async def noPause(seconds):
        return None

    monkeypatch.setattr(music_monitor.asyncio, "sleep", noPause)
    for deezerId, monitored in DEEZER_ARTISTS.items():
        await pool.execute(
            "INSERT INTO artists (name, deezer_id, monitored, has_files, updated_at) "
            "VALUES ($1, $2, $3, FALSE, NOW() - INTERVAL '100 years')",
            f"New Release Artist {deezerId}",
            deezerId,
            monitored,
        )
    yield
    await pool.execute(
        "DELETE FROM albums WHERE deezer_id = ANY($1)", [deezerId * 10 + 1 for deezerId in DEEZER_ARTISTS]
    )
    await pool.execute("DELETE FROM artists WHERE deezer_id = ANY($1)", list(DEEZER_ARTISTS))


async def test_every_artist_gains_its_new_albums_and_monitoring_follows_the_artist(pool, artists):
    result = await music_monitor.async_check_new_releases()
    assert result["status"] == "success" and result["new_albums_added"] >= 2

    rows = await pool.fetch(
        "SELECT ar.deezer_id, al.monitored, al.status, al.has_file FROM albums al JOIN artists ar ON ar.id = al.artist_id "
        "WHERE ar.deezer_id = ANY($1)",
        list(DEEZER_ARTISTS),
    )
    assert {row["deezer_id"]: row["monitored"] for row in rows} == DEEZER_ARTISTS
    assert all(row["status"] == "wanted" and not row["has_file"] for row in rows)

    # A second pass finds the albums already listed.
    await pool.execute(
        "UPDATE artists SET updated_at = NOW() - INTERVAL '100 years' WHERE deezer_id = ANY($1)", list(DEEZER_ARTISTS)
    )
    await music_monitor.async_check_new_releases()
    assert (
        await pool.fetchval(
            "SELECT count(*) FROM albums WHERE deezer_id = ANY($1)", [d * 10 + 1 for d in DEEZER_ARTISTS]
        )
        == 2
    )
