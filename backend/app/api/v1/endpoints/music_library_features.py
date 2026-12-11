"""
Listening features of the music library under /music: playlists with sharing, M3U import
and export, smart and automatic playlists, mood mixes, radio, likes and ratings, the
ReplayGain setting, lyrics, audio analysis, soundtrack links, the folder view and the song
queue of music parties.

Everything personal belongs to the active viewer profile of the request and needs
music.play. Reading soundtrack links and folders needs music.view. Changing soundtrack links
and starting an analysis needs music.manage. Every route that returns tracks applies the
profile's content filter, so a kids profile never receives explicit tracks.

Party queue routes for members take the bearer token and the party id. Guest routes under
/music/party/guest take only the X-Party-Guest header, like the other guest routes, and act
on the token's own party.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from app.api.v1.endpoints.auth import get_current_user, require_permission
from app.core.clock import utcNowNaive
from app.db import get_db
from app.schemas.user import UserWithPermissions
from app.services import (
    music_analysis,
    music_folders,
    music_listening,
    music_lyrics,
    music_mixes,
    music_party,
    music_playlists,
    music_soundtracks,
    profiles,
)
from app.services.music_playlists import Listener, PlaylistError

router = APIRouter()

MediaKind = Literal["track", "album"]
TitleKind = Literal["movie", "show"]
AnalysisKind = Literal["track", "album", "artist"]
PlaylistKind = Literal["manual", "smart"]
Visibility = Literal["private", "shared", "collaborative"]
GainMode = Literal["off", "track", "album"]
MAX_PAGE_SIZE = 500


@dataclass
class MusicClock:
    """UTC now for timestamp columns and the server's local date for daily mixes."""

    now: datetime
    today: date


def musicClock() -> MusicClock:
    """The clock music routes read. Tests replace this dependency to fix the date."""
    return MusicClock(now=utcNowNaive(), today=date.today())


async def musicListener(
    currentUser: UserWithPermissions = Depends(require_permission("music.play")),
    conn: asyncpg.Connection = Depends(get_db),
) -> Listener:
    return Listener(userId=currentUser.id, profile=await profiles.activeProfile(conn, currentUser))


async def musicViewer(
    currentUser: UserWithPermissions = Depends(require_permission("music.view")),
    conn: asyncpg.Connection = Depends(get_db),
) -> Listener:
    return Listener(userId=currentUser.id, profile=await profiles.activeProfile(conn, currentUser))


def _playlistError(error: PlaylistError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


# Playlists


class PlaylistCreate(BaseModel):
    name: str = Field(min_length=1, max_length=music_playlists.NAME_MAX_LENGTH)
    description: Optional[str] = Field(default=None, max_length=2000)
    kind: PlaylistKind = "manual"
    visibility: Visibility = "private"
    rules: Optional[Dict[str, Any]] = None
    sort: Optional[str] = None
    limit: Optional[int] = None
    trackIds: List[int] = Field(default_factory=list, max_length=music_playlists.MAX_TRACKS)
    sharedWith: List[int] = Field(default_factory=list, max_length=500)


class PlaylistUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=music_playlists.NAME_MAX_LENGTH)
    description: Optional[str] = Field(default=None, max_length=2000)
    visibility: Optional[Visibility] = None
    rules: Optional[Dict[str, Any]] = None
    sort: Optional[str] = None
    limit: Optional[int] = None
    sharedWith: Optional[List[int]] = Field(default=None, max_length=500)


class SmartPreview(BaseModel):
    rules: Dict[str, Any]
    sort: Optional[str] = None
    limit: Optional[int] = None


class PlaylistAdd(BaseModel):
    trackIds: Optional[List[int]] = Field(default=None, max_length=music_playlists.MAX_TRACKS)
    albumId: Optional[int] = None
    artistId: Optional[int] = None
    playlistId: Optional[int] = None
    skipDuplicates: bool = True


class PlaylistOrder(BaseModel):
    entryIds: List[int] = Field(max_length=music_playlists.MAX_TRACKS)


class PlaylistMove(BaseModel):
    entryId: int
    toIndex: int = Field(ge=0)


class PlaylistImport(BaseModel):
    name: str = Field(min_length=1, max_length=music_playlists.NAME_MAX_LENGTH)
    content: str = Field(min_length=1, max_length=music_playlists.MAX_IMPORT_BYTES)
    visibility: Visibility = "private"


@router.get("/playlists")
async def listPlaylists(listener: Listener = Depends(musicListener), conn: asyncpg.Connection = Depends(get_db)):
    """The profile's own playlists and the ones other users share, newest change first."""
    return await music_playlists.listPlaylists(conn, listener)


@router.post("/playlists", status_code=status.HTTP_201_CREATED)
async def createPlaylist(
    body: PlaylistCreate, listener: Listener = Depends(musicListener), conn: asyncpg.Connection = Depends(get_db)
):
    try:
        playlist = await music_playlists.createPlaylist(
            conn,
            listener,
            body.name,
            body.description,
            body.kind,
            body.visibility,
            body.rules,
            body.sort,
            body.limit,
            body.trackIds,
            body.sharedWith,
        )
    except PlaylistError as error:
        raise _playlistError(error)
    return await _playlistDetail(conn, playlist, listener)


@router.post("/playlists/preview")
async def previewSmartPlaylist(
    body: SmartPreview,
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
    clock: MusicClock = Depends(musicClock),
):
    """The tracks a smart playlist with these rules would hold for the profile now."""
    try:
        rules, sort, limit = music_playlists._smartFields(body.rules, body.sort, body.limit)
    except PlaylistError as error:
        raise _playlistError(error)
    tracks, total = await music_playlists.smartTracks(
        conn, listener, rules, sort, limit, clock.now, music_playlists.smartSeed(0, listener.profileId, clock.today)
    )
    return {"tracks": tracks, "total": total}


@router.post("/playlists/import", status_code=status.HTTP_201_CREATED)
async def importPlaylist(
    body: PlaylistImport, listener: Listener = Depends(musicListener), conn: asyncpg.Connection = Depends(get_db)
):
    """A manual playlist from M3U or M3U8 text, with the entries that matched no library track."""
    try:
        return await music_playlists.importM3u(
            conn, listener, body.name, body.content.encode("utf-8"), body.visibility
        )
    except PlaylistError as error:
        raise _playlistError(error)


async def _playlistDetail(conn, playlist: Dict[str, Any], listener: Listener, clock: Optional[MusicClock] = None):
    content = await music_playlists.playlistTracks(
        conn, playlist, listener, clock.now if clock else None, clock.today if clock else None
    )
    tracks = content["tracks"]
    cards = [entry["track"] if "track" in entry else entry for entry in tracks]
    summary = music_playlists.summary(
        playlist,
        listener,
        trackCount=content["total"],
        durationSeconds=sum(card.get("durationSeconds") or 0 for card in cards),
        covers=list(dict.fromkeys(card["coverUrl"] for card in cards if card.get("coverUrl")))[:4],
    )
    return {**summary, "tracks": tracks}


@router.get("/playlists/{playlistId}")
async def getPlaylist(
    playlistId: int,
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
    clock: MusicClock = Depends(musicClock),
):
    try:
        playlist = await music_playlists.viewablePlaylist(conn, playlistId, listener)
    except PlaylistError as error:
        raise _playlistError(error)
    return await _playlistDetail(conn, playlist, listener, clock)


@router.patch("/playlists/{playlistId}")
async def updatePlaylist(
    playlistId: int,
    body: PlaylistUpdate,
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Rename, describe, share or change the rules. Only the owner may."""
    try:
        playlist = await music_playlists.updatePlaylist(
            conn, playlistId, listener, body.model_dump(exclude_unset=True)
        )
    except PlaylistError as error:
        raise _playlistError(error)
    return await _playlistDetail(conn, playlist, listener)


@router.delete("/playlists/{playlistId}", status_code=status.HTTP_204_NO_CONTENT)
async def deletePlaylist(
    playlistId: int, listener: Listener = Depends(musicListener), conn: asyncpg.Connection = Depends(get_db)
):
    try:
        await music_playlists.deletePlaylist(conn, playlistId, listener)
    except PlaylistError as error:
        raise _playlistError(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/playlists/{playlistId}/tracks")
async def addPlaylistTracks(
    playlistId: int,
    body: PlaylistAdd,
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Append tracks, an album, an artist's tracks or another playlist's tracks."""
    try:
        await music_playlists.editablePlaylist(conn, playlistId, listener)
        trackIds = await music_playlists.trackIdsFrom(conn, listener, body.model_dump())
        async with conn.transaction():
            return await music_playlists.addTracks(conn, playlistId, listener, trackIds, body.skipDuplicates)
    except PlaylistError as error:
        raise _playlistError(error)


@router.delete("/playlists/{playlistId}/tracks")
async def removePlaylistTracks(
    playlistId: int,
    entryId: List[int] = Query(..., max_length=music_playlists.MAX_TRACKS),
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Remove entries by their entry ids. The same track may appear in several entries."""
    try:
        await music_playlists.editablePlaylist(conn, playlistId, listener)
    except PlaylistError as error:
        raise _playlistError(error)
    return {"removed": await music_playlists.removeEntries(conn, playlistId, entryId)}


@router.put("/playlists/{playlistId}/order", status_code=status.HTTP_204_NO_CONTENT)
async def reorderPlaylist(
    playlistId: int,
    body: PlaylistOrder,
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
):
    try:
        await music_playlists.editablePlaylist(conn, playlistId, listener)
        await music_playlists.reorder(conn, playlistId, body.entryIds)
    except PlaylistError as error:
        raise _playlistError(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/playlists/{playlistId}/move", status_code=status.HTTP_204_NO_CONTENT)
async def movePlaylistEntry(
    playlistId: int,
    body: PlaylistMove,
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
):
    try:
        await music_playlists.editablePlaylist(conn, playlistId, listener)
        await music_playlists.moveEntry(conn, playlistId, body.entryId, body.toIndex)
    except PlaylistError as error:
        raise _playlistError(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/playlists/{playlistId}/export")
async def exportPlaylist(
    playlistId: int,
    pathStyle: Literal["absolute", "relative"] = "absolute",
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
):
    """The playlist as an M3U8 file. relative writes paths from the music root folder."""
    try:
        playlist = await music_playlists.viewablePlaylist(conn, playlistId, listener)
    except PlaylistError as error:
        raise _playlistError(error)
    text = await music_playlists.exportM3u(conn, playlist, listener, relative=pathStyle == "relative")
    fileName = "".join(character for character in playlist["name"] if character.isalnum() or character in " -_")
    fileName = (fileName.strip() or "playlist")[:100]
    return Response(
        content=text,
        media_type="audio/x-mpegurl; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fileName}.m3u8"'},
    )


# Automatic playlists, moods and radio


@router.get("/auto-playlists")
async def listAutoPlaylists(
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
    clock: MusicClock = Depends(musicClock),
):
    """The profile's automatic playlists and mixes that hold tracks, and every mood with its track count."""
    return {
        "playlists": await music_mixes.autoPlaylists(conn, listener.profile, clock.now, clock.today),
        "moods": await music_mixes.moodSummaries(conn, listener.profile),
    }


@router.get("/auto-playlists/{key:path}")
async def getAutoPlaylist(
    key: str,
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
    clock: MusicClock = Depends(musicClock),
):
    playlist = await music_mixes.autoPlaylist(conn, listener.profile, key, clock.now, clock.today)
    if playlist is None:
        raise HTTPException(status_code=404, detail="Playlist not found")
    return playlist


@router.get("/moods/{mood}")
async def getMoodMix(
    mood: str,
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
    clock: MusicClock = Depends(musicClock),
):
    mix = await music_mixes.moodMix(conn, listener.profile, mood, clock.today)
    if mix is None:
        raise HTTPException(status_code=404, detail="Unknown mood")
    return mix


@router.get("/radio")
async def getRadio(
    trackId: Optional[int] = None,
    artistId: Optional[int] = None,
    length: int = Query(music_mixes.RADIO_LENGTH, ge=5, le=200),
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
):
    """A radio from one track or one artist. The seed track plays first."""
    if (trackId is None) == (artistId is None):
        raise HTTPException(status_code=400, detail="Start a radio from a trackId or an artistId.")
    result = await music_mixes.radio(conn, listener.profile, trackId=trackId, artistId=artistId, length=length)
    if result is None:
        raise HTTPException(status_code=404, detail="Track or artist not found")
    return result


# Likes, ratings and plays


class RatingChange(BaseModel):
    liked: Optional[bool] = None
    rating: Optional[int] = Field(default=None, ge=1, le=5)
    clearRating: bool = False


@router.put("/ratings/{mediaType}/{mediaId}")
async def setRating(
    mediaType: MediaKind,
    mediaId: int,
    body: RatingChange,
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Like or unlike, rate from 1 to 5 or clear the rating of a track or album for the profile."""
    if not await music_listening.itemExists(conn, mediaType, mediaId):
        raise HTTPException(status_code=404, detail="Not found")
    async with conn.transaction():
        return await music_listening.setRating(
            conn, listener.profileId, mediaType, mediaId, body.liked, body.rating, body.clearRating
        )


@router.get("/listening")
async def getListening(
    trackId: List[int] = Query(default=[], max_length=MAX_PAGE_SIZE),
    albumId: List[int] = Query(default=[], max_length=MAX_PAGE_SIZE),
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Like, rating, play count and last played time of the named tracks and albums, keyed by id."""
    return await music_listening.listening(conn, listener.profileId, trackId, albumId)


@router.get("/liked/tracks")
async def getLikedTracks(
    page: int = Query(1, ge=1, le=10000),
    limit: int = Query(100, ge=1, le=MAX_PAGE_SIZE),
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
):
    tracks, total = await music_listening.likedTracks(conn, listener.profile, limit, (page - 1) * limit)
    return {"tracks": tracks, "total": total, "page": page, "limit": limit}


@router.get("/liked/albums")
async def getLikedAlbums(listener: Listener = Depends(musicListener), conn: asyncpg.Connection = Depends(get_db)):
    return {"albums": await music_listening.likedAlbums(conn, listener.profile)}


@router.get("/recently-played")
async def getRecentlyPlayed(
    limit: int = Query(50, ge=1, le=MAX_PAGE_SIZE),
    listener: Listener = Depends(musicListener),
    conn: asyncpg.Connection = Depends(get_db),
):
    return {"tracks": await music_listening.recentlyPlayed(conn, listener.profile, limit)}


# Profile setting


class MusicPreferences(BaseModel):
    replayGainMode: GainMode


@router.get("/preferences", response_model=MusicPreferences)
async def getPreferences(listener: Listener = Depends(musicListener), conn: asyncpg.Connection = Depends(get_db)):
    return MusicPreferences(replayGainMode=await music_listening.gainMode(conn, listener.profile))


@router.put("/preferences", response_model=MusicPreferences)
async def setPreferences(
    body: MusicPreferences, listener: Listener = Depends(musicListener), conn: asyncpg.Connection = Depends(get_db)
):
    return MusicPreferences(
        replayGainMode=await music_listening.setGainMode(conn, listener.profileId, body.replayGainMode)
    )


# Track details


async def _visibleTrack(conn, listener: Listener, trackId: int) -> Dict[str, Any]:
    row = await conn.fetchrow("SELECT id, file_path, has_file FROM tracks WHERE id = $1", trackId)
    if row is None or not await profiles.itemVisible(conn, listener.profile, "track", trackId):
        raise HTTPException(status_code=404, detail="Track not found")
    return dict(row)


@router.get("/tracks/{trackId}/lyrics")
async def getLyrics(
    trackId: int, listener: Listener = Depends(musicListener), conn: asyncpg.Connection = Depends(get_db)
):
    """Synced or plain lyrics from an LRC file beside the track or its tags. lines is empty without lyrics."""
    import asyncio

    track = await _visibleTrack(conn, listener, trackId)
    found = await asyncio.to_thread(music_lyrics.readLyrics, track["file_path"] if track["has_file"] else None)
    return found or {"source": None, "synced": False, "lines": []}


@router.get("/tracks/{trackId}/gain")
async def getTrackGain(
    trackId: int, listener: Listener = Depends(musicListener), conn: asyncpg.Connection = Depends(get_db)
):
    """The ReplayGain values of a track and the gain the profile's mode applies, gainDb null for none."""
    gain = await music_listening.trackGain(conn, listener.profile, trackId)
    if gain is None:
        raise HTTPException(status_code=404, detail="Track not found")
    return gain


@router.get("/tracks/{trackId}/analysis")
async def getTrackAnalysis(
    trackId: int, listener: Listener = Depends(musicListener), conn: asyncpg.Connection = Depends(get_db)
):
    await _visibleTrack(conn, listener, trackId)
    row = await conn.fetchrow("SELECT * FROM track_analysis WHERE track_id = $1", trackId)
    if row is None:
        return {"trackId": trackId, "analyzed": False}
    return {
        "trackId": trackId,
        "analyzed": row["loudness_version"] > 0,
        "featuresAnalyzed": row["features_version"] > 0,
        "loudness": row["loudness"],
        "loudnessRange": row["loudness_range"],
        "truePeak": row["true_peak"],
        "trackGain": row["track_gain"],
        "trackPeak": row["track_peak"],
        "tempo": row["tempo"],
        "key": music_listening.keyName(row["musical_key"], row["key_mode"]),
        "keyConfidence": row["key_confidence"],
        "energy": row["energy"],
        "danceability": row["danceability"],
        "moods": list(row["moods"] or []),
        "error": row["error"],
        "analyzedAt": row["analyzed_at"].isoformat() if row["analyzed_at"] else None,
    }


# Analysis


@router.get("/analysis/status")
async def getAnalysisStatus(
    currentUser: UserWithPermissions = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """How many tracks have loudness and feature values, whether the feature library is installed and analysis is on."""
    from app.services.media_analysis import settings

    return {
        **await music_analysis.pendingCounts(conn),
        "featuresAvailable": music_analysis.featuresAvailable(),
        "enabled": await settings.analysisEnabled(conn),
    }


@router.post("/analysis/{kind}/{itemId}", status_code=status.HTTP_202_ACCEPTED)
async def analyzeNow(
    kind: AnalysisKind,
    itemId: int,
    currentUser: UserWithPermissions = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Measure every track of a track, album or artist now, whether media analysis is on or not."""
    tracks = await music_analysis.tracksOf(conn, kind, itemId)
    if not tracks:
        raise HTTPException(status_code=404, detail="No tracks with files found")
    from app.tasks.music_analysis import queueItemAnalysis

    queueItemAnalysis(kind, itemId)
    return {"queued": len(tracks)}


# Soundtracks


class SoundtrackLink(BaseModel):
    mediaType: TitleKind
    mediaId: int


@router.get("/soundtracks/{mediaType}/{mediaId}")
async def getSoundtracks(
    mediaType: TitleKind,
    mediaId: int,
    viewer: Listener = Depends(musicViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    """The soundtrack albums of a movie or show, for the Soundtrack row of its page."""
    return {"albums": await music_soundtracks.soundtracksOf(conn, viewer.profile, mediaType, mediaId)}


@router.get("/albums/{albumId}/soundtrack-for")
async def getSoundtrackTitles(
    albumId: int, viewer: Listener = Depends(musicViewer), conn: asyncpg.Connection = Depends(get_db)
):
    """The movies and shows an album is the soundtrack of that the profile may see."""
    return {"titles": await music_soundtracks.titlesOf(conn, albumId, viewer.profile)}


@router.put("/albums/{albumId}/soundtrack-for", status_code=status.HTTP_204_NO_CONTENT)
async def addSoundtrackLink(
    albumId: int,
    body: SoundtrackLink,
    currentUser: UserWithPermissions = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    if not await music_listening.itemExists(conn, "album", albumId):
        raise HTTPException(status_code=404, detail="Album not found")
    if not await music_soundtracks.titleExists(conn, body.mediaType, body.mediaId):
        raise HTTPException(status_code=404, detail="Title not found")
    await music_soundtracks.addLink(conn, albumId, body.mediaType, body.mediaId)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/albums/{albumId}/soundtrack-for/{mediaType}/{mediaId}", status_code=status.HTTP_204_NO_CONTENT)
async def removeSoundtrackLink(
    albumId: int,
    mediaType: TitleKind,
    mediaId: int,
    currentUser: UserWithPermissions = Depends(require_permission("music.manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Remove a link. Automatic matching never adds it back."""
    if not await music_soundtracks.removeLink(conn, albumId, mediaType, mediaId):
        raise HTTPException(status_code=404, detail="Link not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Folders


@router.get("/folders")
async def getFolderRoots(viewer: Listener = Depends(musicViewer), conn: asyncpg.Connection = Depends(get_db)):
    """The music root folders, the tops of the folder view."""
    return {"roots": await music_folders.roots(conn)}


@router.get("/folders/browse")
async def browseFolder(
    path: str = Query(..., min_length=1, max_length=1000),
    viewer: Listener = Depends(musicViewer),
    conn: asyncpg.Connection = Depends(get_db),
):
    try:
        return await music_folders.folder(conn, viewer.profile, path)
    except music_folders.FolderError as error:
        raise HTTPException(status_code=404, detail=str(error))


# Party queue


class QueueAdd(BaseModel):
    trackIds: List[int] = Field(min_length=1, max_length=music_party.MAX_OPEN_PER_MEMBER)


class QueueHostAdd(BaseModel):
    trackIds: List[int] = Field(min_length=1, max_length=music_party.MAX_QUEUE)


class QueueSettings(BaseModel):
    approvalRequired: bool


class QueueOrder(BaseModel):
    itemIds: List[int] = Field(max_length=music_party.MAX_QUEUE)


def _queueError(error: music_party.PartyQueueError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


async def requirePartyGuest(request: Request, conn: asyncpg.Connection = Depends(get_db)):
    from app.api.v1.endpoints.watch_party import GUEST_HEADER
    from app.services.watch_party import parties

    found = await parties.guestByToken(conn, request.headers.get(GUEST_HEADER))
    if found is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="You are no longer in this watch party.")
    return found


async def _joined(conn, partyId: int, currentUser: UserWithPermissions):
    from app.api.v1.endpoints.watch_party import requireJoined

    party, member = await requireJoined(conn, partyId, currentUser)
    return party, member, member["kind"] == "host"


async def _hosted(conn, partyId: int, currentUser: UserWithPermissions):
    from app.api.v1.endpoints.watch_party import requireHost

    party = await requireHost(conn, partyId, currentUser)
    from app.services.watch_party import parties

    member = await parties.memberByUser(conn, partyId, currentUser.id)
    return party, member


@router.get("/party/guest/queue")
async def guestQueue(guest=Depends(requirePartyGuest), conn: asyncpg.Connection = Depends(get_db)):
    member, party = guest
    if not music_party.isMusicParty(party):
        raise HTTPException(status_code=409, detail="Only a party playing music has a song queue.")
    return await music_party.snapshot(conn, party, member["id"], guest=True)


@router.get("/party/guest/search")
async def guestSearch(
    q: str = Query(..., min_length=1, max_length=200),
    guest=Depends(requirePartyGuest),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Songs a guest can add, found by title, artist or album."""
    member, party = guest
    if not music_party.isMusicParty(party):
        raise HTTPException(status_code=409, detail="Only a party playing music has a song queue.")
    return {"tracks": await music_party.searchSongs(conn, party, q)}


@router.post("/party/guest/queue", status_code=status.HTTP_201_CREATED)
async def guestAdd(body: QueueAdd, guest=Depends(requirePartyGuest), conn: asyncpg.Connection = Depends(get_db)):
    member, party = guest
    try:
        async with conn.transaction():
            added = await music_party.addSongs(conn, party, member, body.trackIds)
    except music_party.PartyQueueError as error:
        raise _queueError(error)
    await music_party.announce(conn, party)
    return {"added": added}


@router.delete("/party/guest/queue/{itemId}", status_code=status.HTTP_204_NO_CONTENT)
async def guestRemove(itemId: int, guest=Depends(requirePartyGuest), conn: asyncpg.Connection = Depends(get_db)):
    member, party = guest
    try:
        await music_party.removeSong(conn, party, itemId, member["id"], isHost=False)
    except music_party.PartyQueueError as error:
        raise _queueError(error)
    await music_party.announce(conn, party)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/party/{partyId}/queue")
async def memberQueue(
    partyId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    party, member, isHost = await _joined(conn, partyId, currentUser)
    if not music_party.isMusicParty(party):
        raise HTTPException(status_code=409, detail="Only a party playing music has a song queue.")
    return {**await music_party.snapshot(conn, party, member["id"], isHost), "isHost": isHost}


@router.get("/party/{partyId}/search")
async def memberSearch(
    partyId: int,
    q: str = Query(..., min_length=1, max_length=200),
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    party, _, _ = await _joined(conn, partyId, currentUser)
    if not music_party.isMusicParty(party):
        raise HTTPException(status_code=409, detail="Only a party playing music has a song queue.")
    return {"tracks": await music_party.searchSongs(conn, party, q)}


@router.post("/party/{partyId}/queue", status_code=status.HTTP_201_CREATED)
async def memberAdd(
    partyId: int,
    body: QueueHostAdd,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    party, member, isHost = await _joined(conn, partyId, currentUser)
    try:
        async with conn.transaction():
            added = await music_party.addSongs(conn, party, member, body.trackIds, isHost=isHost)
    except music_party.PartyQueueError as error:
        raise _queueError(error)
    await music_party.announce(conn, party)
    return {"added": added}


@router.delete("/party/{partyId}/queue/{itemId}", status_code=status.HTTP_204_NO_CONTENT)
async def memberRemove(
    partyId: int,
    itemId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    party, member, isHost = await _joined(conn, partyId, currentUser)
    try:
        await music_party.removeSong(conn, party, itemId, member["id"], isHost)
    except music_party.PartyQueueError as error:
        raise _queueError(error)
    await music_party.announce(conn, party)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/party/{partyId}/queue/settings")
async def queueSettings(
    partyId: int,
    body: QueueSettings,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    party, _ = await _hosted(conn, partyId, currentUser)
    try:
        music_party.requireMusicParty(party)
    except music_party.PartyQueueError as error:
        raise _queueError(error)
    await music_party.setApprovalRequired(conn, partyId, body.approvalRequired)
    await music_party.announce(conn, party)
    return {"approvalRequired": body.approvalRequired}


@router.post("/party/{partyId}/queue/{itemId}/{decision}")
async def decideSong(
    partyId: int,
    itemId: int,
    decision: Literal["approve", "reject"],
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    party, _ = await _hosted(conn, partyId, currentUser)
    try:
        item = await music_party.decide(conn, party, itemId, decision == "approve")
    except music_party.PartyQueueError as error:
        raise _queueError(error)
    await music_party.announce(conn, party)
    return {"id": item["id"], "status": item["status"]}


@router.put("/party/{partyId}/queue/order", status_code=status.HTTP_204_NO_CONTENT)
async def reorderQueue(
    partyId: int,
    body: QueueOrder,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    party, _ = await _hosted(conn, partyId, currentUser)
    try:
        async with conn.transaction():
            await music_party.reorder(conn, party, body.itemIds)
    except music_party.PartyQueueError as error:
        raise _queueError(error)
    await music_party.announce(conn, party)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/party/{partyId}/queue/next")
async def playNext(
    partyId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Play the next queued song. nowPlaying is null when the queue is empty."""
    party, _ = await _hosted(conn, partyId, currentUser)
    try:
        playing = await music_party.advance(conn, party)
    except music_party.PartyQueueError as error:
        raise _queueError(error)
    from app.services.watch_party import parties

    party = await parties.loadParty(conn, partyId)
    await music_party.announce(conn, party, {"nowPlaying": playing})
    return {"nowPlaying": playing}
