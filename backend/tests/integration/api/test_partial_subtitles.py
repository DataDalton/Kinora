"""
Subtitles of a release that plays while it downloads, with an MKV made by ffmpeg and a fake download client. The text
subtitle inside the file is offered from the start and gives the cues of the part that has arrived, a later link reads
further, and the torrent's finished subtitle file next to the video is offered while an unfinished one is not.
"""

import os
import shutil
import subprocess
import uuid

import pytest

from app.core.cache import getCacheClient
from app.services.download_clients.base import TorrentState
from app.services.library_tie_ins import partial, partial_ranges
from app.stream import partial as streamPartial
from tests.integration.api.librarySupport import insertRow
from tests.integration.api.test_library_tie_ins import CHROME, PIECE, PLAY, apiAs, stream, viewer  # noqa: F401
from tests.integration.apiSupport import fakeClient, makeTorrent  # noqa: F401

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

CUES = [(1, "First line early on"), (5, "Second line"), (24, "Third line late"), (28, "Fourth line at the end")]
FOLDER = "Partial.Subs.2024"
VIDEO = f"{FOLDER}/Partial.Subs.2024.mkv"


def timestamp(seconds: float) -> str:
    return f"00:00:{int(seconds):02d},{int(seconds % 1 * 1000):03d}"


@pytest.fixture(scope="module")
def release(tmp_path_factory):
    """An MKV with a SubRip track whose cues spread over its length, and two subtitle files beside it."""
    root = tmp_path_factory.mktemp("partial-subs")
    folder = root / "torrents" / FOLDER
    folder.mkdir(parents=True)
    source = root / "cues.srt"
    source.write_text(
        "\n".join(
            f"{number}\n{timestamp(start)} --> {timestamp(start + 1.5)}\n{text}\n"
            for number, (start, text) in enumerate(CUES, start=1)
        ),
        encoding="utf-8",
    )
    path = str(root / "torrents" / VIDEO)
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=24", "-f", "lavfi",
            "-i", "sine=frequency=440:sample_rate=48000", "-i", str(source), "-map", "0:v", "-map", "1:a",
            "-map", "2:s", "-ac", "2", "-t", "30", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "24",
            "-c:a", "aac", "-c:s", "srt", "-metadata:s:s:0", "language=eng", path,
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    (folder / "Partial.Subs.2024.fr.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nBonjour\n", encoding="utf-8")
    (folder / "Partial.Subs.2024.de.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHal", encoding="utf-8")
    return {"root": str(root), "path": path, "size": os.path.getsize(path)}


def installTorrent(client, infoHash, release, states):
    raw = {"hash": infoHash, "save_path": os.path.join(release["root"], "torrents"), "download_path": ""}

    async def torrentRaw(_hash):
        return {**raw, "seq_dl": True, "f_l_piece_prio": True, "dlspeed": 50_000, "progress": 0.5}

    async def properties(_hash):
        return {"piece_size": PIECE}

    async def pieceStates(_hash):
        return list(states)

    client.get_torrent_raw = torrentRaw
    client.get_torrent_properties = properties
    client.get_piece_states = pieceStates
    client.files[infoHash] = [
        {"index": 0, "name": VIDEO, "size": release["size"], "piece_range": [0, len(states) - 1], "priority": 7},
        {"index": 1, "name": f"{FOLDER}/Partial.Subs.2024.fr.srt", "size": 40, "progress": 1.0, "priority": 1},
        {"index": 2, "name": f"{FOLDER}/Partial.Subs.2024.de.srt", "size": 40, "progress": 0.5, "priority": 1},
    ]


def cueTexts(vtt: str):
    return [text for _start, text in CUES if text in vtt]


async def test_subtitles_inside_a_downloading_file_follow_the_download(
    pool, release, viewer, stream, fakeClient, monkeypatch  # noqa: F811
):
    monkeypatch.setattr(partial, "DATA_ROOT", release["root"])
    monkeypatch.setattr(partial, "START_BYTES", release["size"] // 3)
    monkeypatch.setattr(partial, "START_SHARE", 0.0)
    monkeypatch.setattr(partial, "TAIL_BYTES", PIECE)
    monkeypatch.setattr(streamPartial, "READ_SECONDS", 0.0)

    async def noRefresher(cache, infoHash, entry):
        return False

    monkeypatch.setattr(partial, "ensureRefresher", noRefresher)
    pieces = -(-release["size"] // PIECE)
    present = pieces // 2
    states = [2] * present + [0] * (pieces - present - 2) + [2, 2]
    infoHash = uuid.uuid4().hex + "b" * 8
    movieId = await insertRow(
        pool, "movies", title="Partial Subs", monitored=True, status="downloading", has_file=False
    )
    await pool.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status) "
        "VALUES ($1, 'movie', $2, $3, 'YTS', 'downloading')",
        movieId,
        infoHash,
        FOLDER,
    )
    fakeClient.torrents[infoHash] = makeTorrent(infoHash, FOLDER, state=TorrentState.DOWNLOADING)
    installTorrent(fakeClient, infoHash, release, states)
    target = {"mediaType": "movie", "mediaId": movieId}
    try:
        async with apiAs(viewer, PLAY) as api:
            await api.patch("/auth/me/preferences", json={"playWhileDownloading": True})
            created = await api.post("/library-tie-ins/partial/sessions", json={**target, "capabilities": CHROME})
            assert created.status_code == 200, created.text
            session = created.json()
            try:
                tracks = {track["language"]: track for track in session["subtitleTracks"]}
                assert set(tracks) == {"en", "fr"}, "the unfinished German file is left out"
                inside, beside = tracks["en"], tracks["fr"]
                readable = present * PIECE
                assert session["partial"]["subtitleBytes"] == readable
                assert inside["vttUrl"].endswith(f"&r={readable}") and inside["assUrl"] is None
                assert beside["external"] is True and "&r=" not in beside["vttUrl"]

                early = await stream.get(inside["vttUrl"])
                assert early.status_code == 200, early.text
                assert early.text.startswith("WEBVTT")
                shown = cueTexts(early.text)
                assert "First line early on" in shown and "Fourth line at the end" not in shown

                sidecar = await stream.get(beside["vttUrl"])
                assert sidecar.status_code == 200 and "Bonjour" in sidecar.text

                # The whole file arrives. The status names more readable bytes and a link with them reads every cue.
                cache = await getCacheClient()
                installTorrent(fakeClient, infoHash, release, [2] * pieces)
                await partial_ranges.writeAvailability(
                    cache, infoHash, 0, release["size"], [(0, release["size"] - 1)], True
                )
                status = (await api.get(f"/library-tie-ins/partial/sessions/{session['playSessionId']}")).json()
                assert status["subtitleBytes"] == release["size"]
                later = await stream.get(inside["vttUrl"].replace(f"r={readable}", f"r={status['subtitleBytes']}"))
                assert later.status_code == 200
                assert cueTexts(later.text) == [text for _start, text in CUES]
                again = await stream.get(inside["vttUrl"])
                assert cueTexts(again.text) == shown, "an earlier link keeps its cues"
            finally:
                # A partial MKV converts, and a session left open would hold a conversion slot.
                await api.post(f"/playback/sessions/{session['playSessionId']}/stop", json={})
    finally:
        await pool.execute("DELETE FROM download_history WHERE torrent_hash = $1", infoHash)
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


def test_finished_subtitle_files_beside_the_video_are_offered(tmp_path):
    folder = tmp_path / FOLDER
    folder.mkdir()
    for name in ("Partial.Subs.2024.mkv", "Partial.Subs.2024.en.forced.srt", "other.srt", "Partial.Subs.2024.en.sup"):
        (folder / name).write_bytes(b"x")
    files = [
        {"index": 0, "name": VIDEO, "size": 10, "priority": 7},
        {"index": 1, "name": f"{FOLDER}/Partial.Subs.2024.en.forced.srt", "progress": 1},
        {"index": 2, "name": f"{FOLDER}/other.srt", "progress": 1},
        {"index": 3, "name": f"{FOLDER}/Partial.Subs.2024.en.sup", "progress": 1},
        {"index": 4, "name": f"{FOLDER}/Extras/Partial.Subs.2024.srt", "progress": 1},
    ]
    found = partial.completeSidecars(files, {"name": VIDEO}, str(folder / "Partial.Subs.2024.mkv"))
    # The only video of its folder takes every text subtitle there, and picture subtitles are left out.
    assert [(os.path.basename(entry["path"]), entry["language"], entry["forced"]) for entry in found] == [
        ("Partial.Subs.2024.en.forced.srt", "en", True),
        ("other.srt", None, False),
    ]
    assert partial.subtitleBytes({"size": 9, "complete": True, "prefixBytes": 3}) == 9
    assert partial.subtitleBytes({"size": 9, "complete": False, "prefixBytes": 3}) == 3
