"""
A watch party across items. The host queues episodes when starting and later, moves the party to
the next episode, to a queued entry or to any other title, and everyone follows. Members keep
their membership and chat, guests' sessions of the old item end and their access moves to the
new item only, and the shared position starts over with a sequence number that keeps growing.
Also the reaction replay choice saved per profile.
"""

import time

import pytest

from app.core.webtransport import webtransport_manager
from app.db import get_pool
from app.services.watch_party import parties, state
from app.services.watch_party.hub import partyHub
from app.services.watch_party.messages import handleMemberMessage
from tests.integration.api.librarySupport import insertRow
from tests.integration.api.test_watch_party import (  # noqa: F401
    CHROME,
    FakeSocket,
    bearer,
    client,
    guestHeader,
    guestSessionFor,
    inviteOf,
    joinAsGuest,
    localDelivery,
    login,
    media,
    movies,
    pytestmark,
    sockets,
    stream,
    users,
)


@pytest.fixture
async def show(pool, media):
    """A show with three season 1 episodes and one season 2 episode, all with files."""
    showId = await insertRow(pool, "shows", title="Party Show", status="downloaded", monitored=True)
    episodes = {}
    for key, season, number, path in (
        ("e1", 1, 1, media["Feature"]),
        ("e2", 1, 2, media["Other"]),
        ("e3", 1, 3, media["Other"]),
        ("s2e1", 2, 1, media["Feature"]),
    ):
        episodes[key] = await insertRow(
            pool,
            "episodes",
            show_id=showId,
            season_number=season,
            episode_number=number,
            title=f"Party Episode {key}",
            has_file=True,
            monitored=True,
            file_path=path,
        )
    yield {"id": showId, **episodes}
    await pool.execute(
        "DELETE FROM watch_parties WHERE media_type = 'episode' AND media_id = ANY($1::int[])", list(episodes.values())
    )
    await pool.execute("DELETE FROM episodes WHERE show_id = $1", showId)
    await pool.execute("DELETE FROM shows WHERE id = $1", showId)


async def startEpisodeParty(client, tokens, episodeId, **options) -> dict:
    response = await client.post(
        "/parties", json={"mediaType": "episode", "mediaId": episodeId, **options}, headers=bearer(tokens)
    )
    assert response.status_code == 200, response.text
    return response.json()


async def queueOf(client, partyId, tokens) -> dict:
    response = await client.get(f"/parties/{partyId}/queue", headers=bearer(tokens))
    assert response.status_code == 200, response.text
    return response.json()


def queuedIds(queue: dict) -> list:
    return [entry["mediaId"] for entry in queue["queue"]]


async def test_the_party_moves_to_the_next_episode_and_everyone_follows(
    client, users, show, stream, sockets, localDelivery
):
    host = await users("queue-host")
    member = await users("queue-member")
    hostTokens = await login(client, host)
    memberTokens = await login(client, member)
    snapshot = await startEpisodeParty(client, hostTokens, show["e1"], queueEpisodes="season", pin="4321")
    partyId = snapshot["party"]["id"]

    queue = await queueOf(client, partyId, hostTokens)
    assert queuedIds(queue) == [show["e2"], show["e3"]], "the rest of season 1 only"
    assert queue["isHost"] is True
    assert queue["upNext"]["mediaId"] == show["e2"]
    assert queue["queue"][0]["item"]["subtitle"] == "Party Show S1E2"

    hostSocketId, hostSocket = await sockets(host["id"], hostTokens)
    _, memberSocket = await sockets(member["id"], memberTokens)
    joined = await client.post(f"/parties/{partyId}/join", json={"pin": "4321"}, headers=bearer(memberTokens))
    assert joined.status_code == 200, joined.text
    memberQueue = await queueOf(client, partyId, memberTokens)
    assert memberQueue["isHost"] is False and queuedIds(memberQueue) == [show["e2"], show["e3"]]

    guest = await joinAsGuest(client, inviteOf(snapshot), "Sam", pin="4321")
    assert guest.status_code == 200, guest.text
    guestToken = guest.json()["guestToken"]
    guestSocket = FakeSocket()
    partyHub.attach(partyId, guest.json()["me"]["memberId"], guestSocket)
    oldSession = await guestSessionFor(client, guestToken)
    assert oldSession["media"]["mediaId"] == show["e1"]

    await handleMemberMessage(
        webtransport_manager,
        hostSocketId,
        hostSocket,
        {"type": "party_state", "partyId": partyId, "paused": False, "position": 6.0, "rate": 1.0, "reason": "play"},
    )
    seqBefore = (await state.currentState(partyId))["seq"]

    # Members cannot move the party.
    refused = await client.post(f"/parties/{partyId}/next", headers=bearer(memberTokens))
    assert refused.status_code == 403

    before = time.time()
    moved = await client.post(f"/parties/{partyId}/next", headers=bearer(hostTokens))
    assert moved.status_code == 200, moved.text
    answer = moved.json()
    assert answer["nowPlaying"]["mediaId"] == show["e2"] and answer["nowPlaying"]["status"] == "playing"
    assert answer["party"]["mediaId"] == show["e2"]
    assert answer["party"]["title"].startswith("Party Episode e2")
    assert answer["party"]["rules"]["hasPin"] is True, "the PIN carries over"

    for socket in (memberSocket, hostSocket):
        message = socket.messages("party_moved")[-1]
        assert message["partyId"] == partyId
        assert message["party"]["mediaType"] == "episode" and message["party"]["mediaId"] == show["e2"]
        assert message["state"]["paused"] is False, "a playing party keeps playing"
        assert message["state"]["position"] == 0.0
        assert message["state"]["seq"] == seqBefore + 1
        assert message["state"]["at"] >= before + 1, "the new position starts after a lead"
    guestMoved = guestSocket.messages("party_moved")[-1]
    assert "rules" not in guestMoved["party"] and "hostUserId" not in guestMoved["party"], "guests get the guest view"
    assert guestMoved["party"]["mediaId"] == show["e2"], "a guest's player names the item it finished"
    assert guestMoved["party"]["title"].startswith("Party Episode e2")
    queueMessage = memberSocket.messages("party_queue")[-1]
    assert queueMessage["nowPlaying"]["mediaId"] == show["e2"]
    assert not guestSocket.messages("party_queue"), "guests never see the video queue"

    # The guest's stream of the old item ended, and a new session plays the new item only.
    gone = await stream.get(oldSession["streamUrl"], headers={"Range": "bytes=0-99"})
    assert gone.status_code == 410
    newSession = await guestSessionFor(client, guestToken)
    assert newSession["media"]["mediaId"] == show["e2"]
    part = await stream.get(newSession["streamUrl"], headers={"Range": "bytes=0-99"})
    assert part.status_code == 206

    # Members, guests and chat carry over.
    me = await client.get("/parties/guest/me", headers=guestHeader(guestToken))
    assert me.status_code == 200 and me.json()["party"]["title"].startswith("Party Episode e2")
    memberView = await client.get(f"/parties/{partyId}", headers=bearer(memberTokens))
    assert memberView.json()["me"]["kind"] == "member"
    names = {entry["name"] for entry in memberView.json()["members"]}
    assert {host["username"], member["username"], "Sam"} <= names

    queue = await queueOf(client, partyId, hostTokens)
    assert queue["nowPlaying"]["mediaId"] == show["e2"]
    assert queuedIds(queue) == [show["e3"]]

    # Reactions belong to the item the party plays now.
    async with (await get_pool()).acquire() as conn:
        party = await parties.loadParty(conn, partyId)
        member_ = await parties.joinedMember(conn, partyId, member["id"])
        await parties.addReaction(conn, party, member_["id"], "heart", 2.0)
        stored = await parties.storedReactions(conn, "episode", show["e2"])
    assert {"kind": "heart", "position": 2.0} in stored


async def test_the_host_changes_the_queue_and_moves_the_party_anywhere(client, users, show, movies, localDelivery):
    host = await users("queue-owner")
    member = await users("queue-viewer")
    hostTokens = await login(client, host)
    memberTokens = await login(client, member)
    snapshot = await startEpisodeParty(client, hostTokens, show["e1"], queueCount=1)
    partyId = snapshot["party"]["id"]
    assert queuedIds(await queueOf(client, partyId, hostTokens)) == [show["e2"]]

    added = await client.post(
        f"/parties/{partyId}/queue/episodes", json={"scope": "series"}, headers=bearer(hostTokens)
    )
    assert added.status_code == 201, added.text
    queue = await queueOf(client, partyId, hostTokens)
    assert queuedIds(queue) == [show["e2"], show["e3"], show["s2e1"]], "episodes after the last queued one"

    added = await client.post(
        f"/parties/{partyId}/queue",
        json={"items": [{"mediaType": "movie", "mediaId": movies["Other"]}]},
        headers=bearer(hostTokens),
    )
    assert added.status_code == 201, added.text
    queue = await queueOf(client, partyId, hostTokens)
    assert queue["queue"][-1]["item"]["title"] == "Party Other"

    # Members join to read the queue and cannot change it.
    await client.post(f"/parties/{partyId}/join", json={}, headers=bearer(memberTokens))
    for method, path, body in (
        ("post", f"/parties/{partyId}/queue", {"items": [{"mediaType": "episode", "mediaId": show["e3"]}]}),
        ("post", f"/parties/{partyId}/queue/episodes", {}),
        ("put", f"/parties/{partyId}/queue/order", {"itemIds": []}),
        ("post", f"/parties/{partyId}/move", {"mediaType": "movie", "mediaId": movies["Other"]}),
    ):
        response = await client.request(method, path, json=body, headers=bearer(memberTokens))
        assert response.status_code == 403, (path, response.text)
    response = await client.delete(f"/parties/{partyId}/queue/{queue['queue'][0]['id']}", headers=bearer(memberTokens))
    assert response.status_code == 403

    ids = [entry["id"] for entry in queue["queue"]]
    reordered = await client.put(
        f"/parties/{partyId}/queue/order", json={"itemIds": list(reversed(ids))}, headers=bearer(hostTokens)
    )
    assert reordered.status_code == 204
    queue = await queueOf(client, partyId, hostTokens)
    assert queue["queue"][0]["mediaType"] == "movie"
    assert queue["upNext"]["mediaType"] == "movie"

    removed = await client.delete(f"/parties/{partyId}/queue/{queue['queue'][0]['id']}", headers=bearer(hostTokens))
    assert removed.status_code == 204
    queue = await queueOf(client, partyId, hostTokens)
    target = next(entry for entry in queue["queue"] if entry["mediaId"] == show["e3"])
    played = await client.post(f"/parties/{partyId}/queue/{target['id']}/play", headers=bearer(hostTokens))
    assert played.status_code == 200, played.text
    assert played.json()["party"]["mediaId"] == show["e3"]
    queue = await queueOf(client, partyId, hostTokens)
    assert show["e3"] not in queuedIds(queue) and queue["nowPlaying"]["mediaId"] == show["e3"]

    # Any title the host may play, here a movie that is not queued.
    moved = await client.post(
        f"/parties/{partyId}/move",
        json={"mediaType": "movie", "mediaId": movies["Feature"]},
        headers=bearer(hostTokens),
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["party"]["mediaType"] == "movie"
    assert moved.json()["party"]["title"].startswith("Party Feature")
    queue = await queueOf(client, partyId, hostTokens)
    assert queue["nowPlaying"] is None, "the queued entry that played is done"

    cleared = await client.delete(f"/parties/{partyId}/queue", headers=bearer(hostTokens))
    assert cleared.status_code == 204
    queue = await queueOf(client, partyId, hostTokens)
    assert queue["queue"] == [] and queue["upNext"] is None, "a movie has no next episode"
    stay = await client.post(f"/parties/{partyId}/next", headers=bearer(hostTokens))
    assert stay.status_code == 200 and stay.json()["nowPlaying"] is None
    assert stay.json()["party"]["mediaType"] == "movie"

    missing = await client.post(
        f"/parties/{partyId}/move", json={"mediaType": "movie", "mediaId": 987654321}, headers=bearer(hostTokens)
    )
    assert missing.status_code == 404


async def test_a_kids_profile_member_is_sent_out_when_the_party_moves_to_what_it_cannot_see(
    pool, client, users, movies, sockets, localDelivery
):
    host = await users("kids-host")
    kid = await users("kids-member")
    adult = await users("kids-adult")
    await pool.execute(
        "INSERT INTO viewer_profiles (user_id, name, is_kids, max_age) VALUES ($1, 'Kid', TRUE, 12)", kid["id"]
    )
    certify = "UPDATE movies SET certifications = $2::jsonb WHERE id = $1"
    await pool.execute(certify, movies["Feature"], {"US": "PG"})
    try:
        assert await pool.fetchval("SELECT age_rating FROM movies WHERE id = $1", movies["Feature"]) is not None
        hostTokens = await login(client, host)
        kidTokens = await login(client, kid)
        adultTokens = await login(client, adult)
        started = await client.post(
            "/parties", json={"mediaType": "movie", "mediaId": movies["Feature"]}, headers=bearer(hostTokens)
        )
        assert started.status_code == 200, started.text
        partyId = started.json()["party"]["id"]
        _, kidSocket = await sockets(kid["id"], kidTokens)
        _, adultSocket = await sockets(adult["id"], adultTokens)
        for tokens in (kidTokens, adultTokens):
            joined = await client.post(f"/parties/{partyId}/join", json={}, headers=bearer(tokens))
            assert joined.status_code == 200, joined.text

        moved = await client.post(
            f"/parties/{partyId}/move",
            json={"mediaType": "movie", "mediaId": movies["Other"]},
            headers=bearer(hostTokens),
        )
        assert moved.status_code == 200, moved.text
        assert adultSocket.messages("party_moved")[-1]["party"]["mediaId"] == movies["Other"]
        assert not kidSocket.messages("party_moved"), "the kids profile never hears the new title"
        removed = kidSocket.messages("party_removed")[-1]
        assert removed["partyId"] == partyId and "can't watch" in removed["reason"]
        names = {entry["name"] for entry in moved.json()["members"]}
        assert adult["username"] in names and kid["username"] not in names
        hidden = await client.get(f"/parties/{partyId}", headers=bearer(kidTokens))
        assert hidden.status_code == 404

        # Back on an item the profile may see, the kid may join again.
        back = await client.post(
            f"/parties/{partyId}/move",
            json={"mediaType": "movie", "mediaId": movies["Feature"]},
            headers=bearer(hostTokens),
        )
        assert back.status_code == 200, back.text
        rejoined = await client.post(f"/parties/{partyId}/join", json={}, headers=bearer(kidTokens))
        assert rejoined.status_code == 200, rejoined.text
    finally:
        await pool.execute(certify, movies["Feature"], None)
        await pool.execute("DELETE FROM viewer_profiles WHERE user_id = $1", kid["id"])


async def test_with_nothing_queued_an_episode_party_plays_the_next_episode(client, users, show, localDelivery):
    host = await users("queue-next")
    hostTokens = await login(client, host)
    snapshot = await startEpisodeParty(client, hostTokens, show["e3"])
    partyId = snapshot["party"]["id"]
    queue = await queueOf(client, partyId, hostTokens)
    assert queue["queue"] == [] and queue["upNext"]["mediaId"] == show["s2e1"]
    moved = await client.post(f"/parties/{partyId}/next", headers=bearer(hostTokens))
    assert moved.status_code == 200, moved.text
    assert moved.json()["nowPlaying"]["mediaId"] == show["s2e1"]
    assert moved.json()["nowPlaying"]["id"] is None
    assert moved.json()["party"]["mediaId"] == show["s2e1"]
    assert (await queueOf(client, partyId, hostTokens))["upNext"] is None

    # A paused party stays paused on the next item.
    await state.saveChange(partyId, state.StateChange(paused=True, position=3.0), 0)
    back = await client.post(
        f"/parties/{partyId}/move", json={"mediaType": "episode", "mediaId": show["e1"]}, headers=bearer(hostTokens)
    )
    assert back.json()["state"]["paused"] is True and back.json()["state"]["position"] == 0.0


async def test_reaction_replay_is_saved_per_profile(client, users, movies):
    first = await users("replay-a")
    second = await users("replay-b")
    firstTokens = await login(client, first)
    secondTokens = await login(client, second)
    path = f"/parties/reactions/movie/{movies['Feature']}"
    assert (await client.get(path, headers=bearer(firstTokens))).json()["showReactions"] is False
    saved = await client.put("/parties/reaction-replay", json={"enabled": True}, headers=bearer(firstTokens))
    assert saved.status_code == 200 and saved.json() == {"showReactions": True}
    assert (await client.get(path, headers=bearer(firstTokens))).json()["showReactions"] is True
    assert (await client.get(path, headers=bearer(secondTokens))).json()["showReactions"] is False
    assert (await client.put("/parties/reaction-replay", json={"enabled": True})).status_code == 401
