"""A downloaded track is recorded against its album, which the import and the album history read."""

from app.services.download_folder import recordTarget


class FakeConn:
    def __init__(self, albumId):
        self.albumId = albumId
        self.queries = []

    async def fetchval(self, query, *args):
        self.queries.append((query, args))
        return self.albumId


async def test_a_track_is_recorded_as_its_album():
    conn = FakeConn(albumId=12)
    assert await recordTarget(conn, "track", 345) == ("album", 12)
    assert conn.queries[0][1] == (345,)


async def test_other_types_are_recorded_as_given():
    conn = FakeConn(albumId=None)
    for mediaType in ("movie", "show", "anime", "album"):
        assert await recordTarget(conn, mediaType, 7) == (mediaType, 7)
    assert conn.queries == []
