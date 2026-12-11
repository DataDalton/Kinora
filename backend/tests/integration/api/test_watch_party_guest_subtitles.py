"""
Watch party guests get the subtitle tracks the player draws itself, ASS with the file's fonts,
PGS and WebVTT, through their guest session's stream token. The links work for the guest's own
session only and stop when the guest is removed.
"""

import pytest

from tests.integration.api.test_subtitles import FONT_BYTES, library, media  # noqa: F401
from tests.integration.api.test_watch_party import (  # noqa: F401
    bearer,
    client,
    guestSessionFor,
    inviteOf,
    joinAsGuest,
    localDelivery,
    login,
    pytestmark,
    stream,
    users,
)


def byFormat(session):
    found = {}
    for track in session["subtitleTracks"]:
        found.setdefault(track["format"], track)
    return found


async def test_a_guest_gets_ass_with_fonts_pgs_and_webvtt(client, users, library, stream, localDelivery):
    host = await users("subs-host")
    hostTokens = await login(client, host)
    started = await client.post(
        "/parties", json={"mediaType": "movie", "mediaId": library["film"]}, headers=bearer(hostTokens)
    )
    assert started.status_code == 200, started.text
    snapshot = started.json()
    guest = await joinAsGuest(client, inviteOf(snapshot), "Sam")
    assert guest.status_code == 200, guest.text
    guestToken = guest.json()["guestToken"]
    session = await guestSessionFor(client, guestToken)
    tracks = byFormat(session)
    assert {"text", "ass", "pgs"} <= set(tracks)

    text = await stream.get(tracks["text"]["url"])
    assert text.status_code == 200 and text.text.startswith("WEBVTT")
    ass = await stream.get(tracks["ass"]["assUrl"])
    assert ass.status_code == 200 and "[Script Info]" in ass.text
    pgs = await stream.get(tracks["pgs"]["supUrl"])
    assert pgs.status_code == 200 and pgs.content[:2] == b"PG"

    assert session["fontsUrl"]
    listed = await stream.get(session["fontsUrl"])
    assert listed.status_code == 200
    [font] = listed.json()
    assert (await stream.get(font["url"])).content == FONT_BYTES
    assert [link["name"] for link in session["fonts"]] == ["Body.ttf"]
    assert (await stream.get(session["fonts"][0]["url"])).content == FONT_BYTES

    # Removing the guest ends the session, and its subtitle links with it.
    memberId = guest.json()["me"]["memberId"]
    removed = await client.post(
        f"/parties/{snapshot['party']['id']}/members/{memberId}/remove", headers=bearer(hostTokens)
    )
    assert removed.status_code == 204
    assert (await stream.get(tracks["ass"]["assUrl"])).status_code == 410
    assert (await stream.get(tracks["pgs"]["supUrl"])).status_code == 410


@pytest.fixture(autouse=True)
async def endParties(pool, library):
    yield
    await pool.execute("DELETE FROM watch_parties WHERE media_type = 'movie' AND media_id = $1", library["film"])
