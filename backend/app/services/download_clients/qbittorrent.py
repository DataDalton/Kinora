from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime
import asyncio
import json
import re

from app.services.download_clients.base import (
    USE_GLOBAL_LIMIT,
    BaseDownloadClient,
    TorrentInfo,
    TorrentState,
)
from app.core.config import settings
from app.core.http_client import UnreachableHold, http_get, http_post

# The only tag on a metadata-only torrent the mesh malware check added. Seeding rules and the
# VPN kill switch never resume one, and a real download of the same hash replaces it.
METADATA_CHECK_TAG = "kinora-mesh-check"

# Tags of a torrent mesh seed help re-added from the library files. Every one carries the
# first, and one whose recheck has not passed yet also carries the second. Seeding rules,
# auto-recovery and the import monitor leave both alone, and the VPN kill switch stops a
# pending one without ever starting it again, since it points at library files.
SEED_HELP_TAG = "kinora-mesh-seedhelp"
SEED_HELP_PENDING_TAG = "kinora-mesh-seedhelp-pending"

# Every torrent state qBittorrent reports, mapped to the client neutral state. A state
# missing here, such as qBittorrent's own "unknown", reads as queued, so it never counts
# as downloading or seeding.
RAW_STATES: Dict[str, TorrentState] = {
    "downloading": TorrentState.DOWNLOADING,
    "stalledDL": TorrentState.DOWNLOADING,
    "forcedDL": TorrentState.DOWNLOADING,
    "metaDL": TorrentState.DOWNLOADING,
    "forcedMetaDL": TorrentState.DOWNLOADING,
    "uploading": TorrentState.SEEDING,
    "stalledUP": TorrentState.SEEDING,
    "forcedUP": TorrentState.SEEDING,
    "pausedDL": TorrentState.PAUSED,
    "pausedUP": TorrentState.PAUSED,
    # qBittorrent 5 reports paused torrents as stopped.
    "stoppedDL": TorrentState.PAUSED,
    "stoppedUP": TorrentState.PAUSED,
    "checkingDL": TorrentState.CHECKING,
    "checkingUP": TorrentState.CHECKING,
    "checkingResumeData": TorrentState.CHECKING,
    "queuedForChecking": TorrentState.CHECKING,
    "moving": TorrentState.CHECKING,
    "allocating": TorrentState.CHECKING,
    "queuedDL": TorrentState.QUEUED,
    "queuedUP": TorrentState.QUEUED,
    "error": TorrentState.ERROR,
    "missingFiles": TorrentState.ERROR,
}
UNKNOWN_RAW_STATE = TorrentState.QUEUED


def stateFromRaw(raw: Optional[str]) -> TorrentState:
    """The client neutral state of a qBittorrent state name."""
    return RAW_STATES.get(raw or "", UNKNOWN_RAW_STATE)


def rawStatesFor(*states: TorrentState) -> frozenset:
    """The qBittorrent state names that map to any of the given states."""
    return frozenset(raw for raw, state in RAW_STATES.items() if state in states)


class QBittorrentClient(BaseDownloadClient):
    """
    qBittorrent download client implementation
    Uses qBittorrent Web API
    """

    name = "qBittorrent"
    client_type = "qbittorrent"

    def __init__(
        self,
        host: str = None,
        port: int = None,
        username: str = None,
        password: str = None,
        use_ssl: bool = False,
    ):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.use_ssl = use_ssl

        self.base_url = None
        if self.host and self.port:
            protocol = "https" if self.use_ssl else "http"
            self.base_url = f"{protocol}://{self.host}:{self.port}/api/v2"

        self._cookie: Optional[str] = None
        # Fails requests at once for a while after one could not reach qBittorrent.
        self._hold = UnreachableHold(f"qBittorrent at {self.base_url}")
        # The download_clients row values this client was built from, set by get_qbittorrent_client.
        self._builtFrom: Optional[Tuple] = None

    async def _login(self) -> bool:
        """
        Authenticate with qBittorrent. A rejected login reloads the credentials from the
        database once and retries, because another process may have rotated the password
        (see ensure_qbittorrent_hardened) after this client was created.
        """
        if await self._try_login():
            return True
        if await self._reload_credentials():
            return await self._try_login()
        return False

    async def _try_login(self) -> bool:
        response = await self._hold.send(
            http_post,
            f"{self.base_url}/auth/login",
            data={"username": self.username, "password": self.password},
        )
        if response.text == "Ok.":
            self._cookie = response.cookies.get("SID")
            return True
        return False

    async def _reload_credentials(self) -> bool:
        """Read this client's username and password from the database. True when they changed."""
        try:
            from app.db import get_pool
            from app.core.security import decrypt_value

            pool = await get_pool()
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT username, encrypted_password FROM download_clients "
                    "WHERE client_type = 'qbittorrent' AND host = $1 AND port = $2 LIMIT 1",
                    self.host,
                    self.port,
                )
            if not row:
                return False
            password = decrypt_value(row["encrypted_password"])
            if row["username"] == self.username and password == self.password:
                return False
            self.username, self.password = row["username"], password
            return True
        except Exception:
            return False

    async def _request(
        self,
        method: str,
        endpoint: str,
        data: Optional[Dict[str, Any]] = None,
        files: Optional[Dict[str, Any]] = None,
        _reauth: bool = True,
    ) -> Any:
        """Make authenticated request to qBittorrent API"""
        if not self._cookie:
            await self._login()

        cookies = {"SID": self._cookie} if self._cookie else None

        if method == "GET":
            response = await self._hold.send(http_get, f"{self.base_url}/{endpoint}", params=data, cookies=cookies)
        else:
            response = await self._hold.send(
                http_post,
                f"{self.base_url}/{endpoint}",
                data=data,
                files=files,
                cookies=cookies,
            )

        # A 403 means the session expired. Re-login and retry exactly once so a
        # persistently rejecting client (bad credentials) surfaces as an error
        # instead of recursing until RecursionError.
        if response.status_code == 403 and _reauth:
            self._cookie = None
            await self._login()
            return await self._request(method, endpoint, data, files, _reauth=False)

        response.raise_for_status()

        if response.text:
            try:
                return response.json()
            except Exception:
                return response.text

        return None

    async def test_connection(self) -> bool:
        """Test if qBittorrent is reachable"""
        try:
            version = await self._request("GET", "app/version")
            return version is not None
        except Exception:
            return False

    @staticmethod
    def _magnet_hash(torrent: str) -> Optional[str]:
        """Extract the v1 info hash (40-char hex) from a magnet URI, if present."""
        match = re.search(r"xt=urn:btih:([0-9a-fA-F]{40})", torrent)
        return match.group(1).lower() if match else None

    async def webapi_version(self) -> Optional[Tuple[int, ...]]:
        """The WebUI API version as a tuple of numbers, or None when it cannot be read."""
        try:
            text = await self._request("GET", "app/webapiVersion")
        except Exception:
            return None
        try:
            return tuple(int(part) for part in str(text).strip().strip('"').split("."))
        except ValueError:
            return None

    async def _remove_metadata_check(self, infoHash: Optional[str]) -> None:
        """
        Remove a metadata-only torrent the mesh malware check added for this hash, so a real
        download of the same torrent is added fresh with its own path, category and tags.
        Such a torrent has no file data, and its files are never deleted.
        """
        if not infoHash:
            return
        try:
            existing = await self.get_torrent(infoHash)
        except Exception:
            return
        if existing and set(existing.tags or []) == {METADATA_CHECK_TAG} and not existing.downloaded:
            await self.delete_torrent(existing.hash, delete_files=False)
        elif existing and SEED_HELP_PENDING_TAG in (existing.tags or []) and not existing.downloaded:
            # Seed help's torrent before its recheck passed. Its files are library files and stay.
            await self.delete_torrent(existing.hash, delete_files=False)

    async def add_torrent(
        self,
        torrent: str,
        save_path: Optional[str] = None,
        category: Optional[str] = None,
        tags: Optional[List[str]] = None,
        paused: bool = False,
        known_hash: Optional[str] = None,
        stop_condition: Optional[str] = None,
    ) -> str:
        """
        Add a torrent (magnet or .torrent URL) and return its info hash.

        qBittorrent's add endpoint does not return the hash, so it is resolved in
        this order: a caller-supplied known_hash, the hash embedded in a magnet URI,
        then the hash that newly appears in the torrent list after adding.

        A kinora-indexer:// link from a user-defined indexer is fetched by that indexer
        with its own credentials, and the .torrent file is uploaded as it is, so a private
        torrent keeps its private flag and tracker list.

        stop_condition is qBittorrent's stopCondition, such as MetadataReceived, which
        starts the torrent and stops it again the moment its metadata arrives. The torrent
        is then added started even when qBittorrent adds new torrents stopped.
        """
        from app.services.indexers.custom.privatelink import isPrivateLink, resolveLink

        fileBytes = None
        if isPrivateLink(torrent):
            resolved = await resolveLink(torrent)
            known_hash = known_hash or resolved.infoHash
            if resolved.magnet:
                torrent = resolved.magnet
            else:
                fileBytes = resolved.fileBytes

        if stop_condition is None:
            await self._remove_metadata_check((known_hash or self._magnet_hash(torrent) or "").lower() or None)

        # Snapshot existing hashes before adding so the new one can be identified
        # even for .torrent URLs that carry no hash in the input string.
        existing = {t.hash.lower() for t in await self.get_torrents()}

        data = {"urls": torrent} if fileBytes is None else {}
        if save_path:
            data["savepath"] = save_path
        if category:
            data["category"] = category
        if tags:
            data["tags"] = ",".join(tags)
        if paused:
            # qBittorrent 5.x renamed this parameter; send both so the torrent is
            # added stopped on every version for the validate-before-resume flow.
            data["paused"] = "true"
            data["stopped"] = "true"
        elif stop_condition:
            data["paused"] = "false"
            data["stopped"] = "false"
            data["stopCondition"] = stop_condition

        if fileBytes is None:
            await self._request("POST", "torrents/add", data=data)
        else:
            await self._upload_torrent_file(fileBytes, data)

        target = (known_hash or self._magnet_hash(torrent) or "").lower() or None
        return await self._resolve_added_hash(target, existing)

    async def _upload_torrent_file(self, fileBytes: bytes, data: Dict[str, str]) -> None:
        """Add a torrent from the bytes of a .torrent file, signing in again once when the session expired."""
        from curl_cffi import CurlMime
        from app.core.http_client import get_http_client

        for attempt in range(2):
            if not self._cookie:
                await self._login()
            mime = CurlMime()
            mime.addpart(
                name="torrents",
                content_type="application/x-bittorrent",
                filename="release.torrent",
                data=fileBytes,
            )
            try:
                client = await get_http_client()
                response = await self._hold.send(
                    client.post,
                    f"{self.base_url}/torrents/add",
                    data=dict(data),
                    multipart=mime,
                    cookies={"SID": self._cookie} if self._cookie else None,
                )
            finally:
                mime.close()
            if response.status_code == 403 and attempt == 0:
                self._cookie = None
                continue
            response.raise_for_status()
            if (response.text or "").strip().lower().startswith("fails"):
                raise Exception("qBittorrent did not accept the .torrent file")
            return

    async def _resolve_added_hash(
        self,
        target: Optional[str],
        existing: set,
        max_attempts: int = 20,
        delay: float = 0.5,
    ) -> str:
        """
        Poll the torrent list until the added torrent is identifiable, by either the
        target hash appearing or a single new hash showing up versus the pre-add set.
        """
        for _ in range(max_attempts):
            torrents = await self.get_torrents()
            by_hash = {t.hash.lower(): t.hash for t in torrents}
            if target and target in by_hash:
                return by_hash[target]
            new_hashes = [orig for lower, orig in by_hash.items() if lower not in existing]
            if len(new_hashes) == 1:
                return new_hashes[0]
            if new_hashes and target is None:
                # Multiple new torrents and no target to disambiguate: take the first.
                return new_hashes[0]
            await asyncio.sleep(delay)

        if target:
            # The add succeeded and the hash is known even if the list has not caught up.
            return target
        raise Exception("Torrent was added but did not appear in qBittorrent in time")

    async def get_torrents(
        self,
        hashes: Optional[List[str]] = None,
        category: Optional[str] = None,
        tag: Optional[str] = None,
        filter: Optional[str] = None,
    ) -> List[TorrentInfo]:
        """Get list of torrents"""
        params = {}
        if hashes:
            params["hashes"] = "|".join(hashes)
        if category:
            params["category"] = category
        if tag:
            params["tag"] = tag
        if filter:
            params["filter"] = filter

        data = await self._request("GET", "torrents/info", data=params)

        if not data:
            return []

        return [self._parse_torrent(t) for t in data]

    async def get_torrent(self, hash: str) -> Optional[TorrentInfo]:
        """Get specific torrent"""
        torrents = await self.get_torrents(hashes=[hash])
        return torrents[0] if torrents else None

    async def is_private_torrent(self, hash: str) -> Optional[bool]:
        """Whether the torrent carries the private flag. None while metadata is missing or the client cannot say."""
        try:
            properties = await self._request("GET", "torrents/properties", data={"hash": hash})
        except Exception:
            return None
        if isinstance(properties, dict) and isinstance(properties.get("is_private"), bool):
            return properties["is_private"]
        return None

    async def get_torrent_properties(self, hash: str) -> Dict[str, Any]:
        """The general properties of one torrent, including its connection count, cap and private flag."""
        data = await self._request("GET", "torrents/properties", data={"hash": hash})
        return data if isinstance(data, dict) else {}

    async def get_torrent_peers(self, hash: str) -> Dict[str, Dict[str, Any]]:
        """The peers one torrent is connected to, keyed by ip:port, each with its ip, port and transfer speeds."""
        data = await self._request("GET", "sync/torrentPeers", data={"hash": hash, "rid": 0})
        peers = data.get("peers") if isinstance(data, dict) else None
        return peers if isinstance(peers, dict) else {}

    async def add_peers(self, hash: str, peers: List[str]) -> bool:
        """Ask qBittorrent to connect one torrent to the given ip:port peers. Peers are only added, never banned."""
        if not peers:
            return False
        await self._request("POST", "torrents/addPeers", data={"hashes": hash, "peers": "|".join(peers)})
        return True

    async def _request_with_fallback(self, primary: str, fallback: str, hash: str) -> None:
        """
        Call a torrents endpoint, falling back to a legacy name on 404. qBittorrent 5.x
        renamed pause/resume to stop/start; this keeps both API versions working.
        """
        try:
            await self._request("POST", primary, data={"hashes": hash})
        except Exception as exc:
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            if status_code == 404:
                await self._request("POST", fallback, data={"hashes": hash})
            else:
                raise

    async def pause_torrent(self, hash: str) -> bool:
        """Pause (stop) a torrent. Uses the v5 endpoint with a v4 fallback."""
        await self._request_with_fallback("torrents/stop", "torrents/pause", hash)
        return True

    async def resume_torrent(self, hash: str) -> bool:
        """Resume (start) a torrent. Uses the v5 endpoint with a v4 fallback."""
        await self._request_with_fallback("torrents/start", "torrents/resume", hash)
        return True

    async def delete_torrent(self, hash: str, delete_files: bool = False) -> bool:
        """Delete a torrent"""
        await self._request(
            "POST",
            "torrents/delete",
            data={"hashes": hash, "deleteFiles": str(delete_files).lower()},
        )
        return True

    async def set_category(self, hash: str, category: str) -> bool:
        """Set torrent category"""
        await self._request("POST", "torrents/setCategory", data={"hashes": hash, "category": category})
        return True

    async def set_tags(self, hash: str, tags: List[str]) -> bool:
        """Set torrent tags"""
        await self._request("POST", "torrents/addTags", data={"hashes": hash, "tags": ",".join(tags)})
        return True

    async def remove_tags(self, hash: str, tags: List[str]) -> bool:
        """Remove specific tags from a torrent"""
        await self._request("POST", "torrents/removeTags", data={"hashes": hash, "tags": ",".join(tags)})
        return True

    async def add_category(self, name: str, save_path: str) -> bool:
        """Add or update a category"""
        await self._request("POST", "torrents/createCategory", data={"category": name, "savePath": save_path})
        return True

    async def get_torrent_files(self, hash: str) -> List[Dict[str, Any]]:
        """Get list of files in torrent"""
        files = await self._request("GET", "torrents/files", data={"hash": hash})
        return files or []

    async def set_file_priority(self, hash: str, file_indexes: List[int], priority: int) -> bool:
        """Set the download priority of files by index. Priority 0 means do not download."""
        if not file_indexes:
            return True
        await self._request(
            "POST",
            "torrents/filePrio",
            data={"hash": hash, "id": "|".join(str(i) for i in file_indexes), "priority": priority},
        )
        return True

    async def set_share_limits(
        self,
        hash: str,
        ratio_limit: float,
        seeding_time_limit: int,
        inactive_seeding_time_limit: int = USE_GLOBAL_LIMIT,
    ) -> bool:
        """Set per-torrent ratio and seeding-time limits, times in minutes."""
        await self._request(
            "POST",
            "torrents/setShareLimits",
            data={
                "hashes": hash,
                "ratioLimit": ratio_limit,
                "seedingTimeLimit": seeding_time_limit,
                "inactiveSeedingTimeLimit": inactive_seeding_time_limit,
            },
        )
        return True

    async def recheck_torrent(self, hash: str) -> bool:
        """Force a data recheck of the torrent"""
        await self._request("POST", "torrents/recheck", data={"hashes": hash})
        return True

    async def reannounce_torrent(self, hash: str) -> bool:
        """Force a reannounce to trackers"""
        await self._request("POST", "torrents/reannounce", data={"hashes": hash})
        return True

    async def set_force_start(self, hash: str, enabled: bool) -> bool:
        """Enable or disable force-start (bypass queue limits)"""
        await self._request(
            "POST",
            "torrents/setForceStart",
            data={"hashes": hash, "value": "true" if enabled else "false"},
        )
        return True

    async def set_super_seeding(self, hash: str, enabled: bool) -> bool:
        """Enable or disable super-seeding mode"""
        await self._request(
            "POST",
            "torrents/setSuperSeeding",
            data={"hashes": hash, "value": "true" if enabled else "false"},
        )
        return True

    async def set_sequential_download(self, hash: str, enabled: bool) -> bool:
        """Enable or disable sequential download.

        qBittorrent only exposes a toggle, so read the current state and toggle
        only when it differs from the requested value.
        """
        torrent = await self.get_torrent(hash)
        if torrent is not None and torrent.sequential_download == enabled:
            return True
        await self._request("POST", "torrents/toggleSequentialDownload", data={"hashes": hash})
        return True

    async def get_torrent_raw(self, hash: str) -> Optional[Dict[str, Any]]:
        """One torrent as qBittorrent lists it, with fields TorrentInfo leaves out such as download_path."""
        data = await self._request("GET", "torrents/info", data={"hashes": hash})
        return data[0] if isinstance(data, list) and data else None

    async def set_first_last_piece_priority(self, hash: str, enabled: bool) -> bool:
        """Download the first and last pieces of each file first. qBittorrent only exposes a toggle."""
        raw = await self.get_torrent_raw(hash)
        if raw is not None and bool(raw.get("f_l_piece_prio")) == enabled:
            return True
        await self._request("POST", "torrents/toggleFirstLastPiecePrio", data={"hashes": hash})
        return True

    async def set_queue_priority(self, hash: str, action: str) -> bool:
        """Change queue priority. action: 'top' | 'bottom' | 'up' | 'down'."""
        endpoint_map = {
            "top": "torrents/topPrio",
            "bottom": "torrents/bottomPrio",
            "up": "torrents/increasePrio",
            "down": "torrents/decreasePrio",
        }
        endpoint = endpoint_map.get(action)
        if not endpoint:
            raise ValueError(f"Invalid queue action: {action}")
        await self._request("POST", endpoint, data={"hashes": hash})
        return True

    async def set_torrent_speed_limits(self, hash: str, download_limit: int, upload_limit: int) -> bool:
        """Set per-torrent download/upload limits in bytes/s (0 = unlimited)."""
        await self._request(
            "POST",
            "torrents/setDownloadLimit",
            data={"hashes": hash, "limit": download_limit},
        )
        await self._request(
            "POST",
            "torrents/setUploadLimit",
            data={"hashes": hash, "limit": upload_limit},
        )
        return True

    async def set_global_speed_limits(self, download_limit: int, upload_limit: int) -> bool:
        """Set global download/upload limits in bytes/s (0 = unlimited)."""
        await self._request("POST", "transfer/setDownloadLimit", data={"limit": download_limit})
        await self._request("POST", "transfer/setUploadLimit", data={"limit": upload_limit})
        return True

    async def toggle_alternative_speed_limits(self) -> bool:
        """Toggle the alternative (scheduled) speed-limit mode"""
        await self._request("POST", "transfer/toggleSpeedLimitsMode")
        return True

    async def get_transfer_info(self) -> Dict[str, Any]:
        """Get global transfer info (speeds, totals, alt-speed state)."""
        data = await self._request("GET", "transfer/info")
        return data or {}

    async def get_preferences(self) -> Dict[str, Any]:
        """Get qBittorrent application preferences."""
        data = await self._request("GET", "app/preferences")
        return data or {}

    async def set_preferences(self, prefs: Dict[str, Any]) -> bool:
        """Set qBittorrent application preferences."""
        await self._request("POST", "app/setPreferences", data={"json": json.dumps(prefs)})
        return True

    async def set_upload_limit(self, hash: str, limit: int) -> bool:
        """Set one torrent's upload limit in bytes per second, 0 for no limit of its own."""
        await self._request("POST", "torrents/setUploadLimit", data={"hashes": hash, "limit": limit})
        return True

    async def set_download_limit(self, hash: str, limit: int) -> bool:
        """Set one torrent's download limit in bytes per second, 0 for no limit of its own."""
        await self._request("POST", "torrents/setDownloadLimit", data={"hashes": hash, "limit": limit})
        return True

    async def rename_file(self, hash: str, old_path: str, new_path: str) -> bool:
        """Rename one file of a torrent, as a path relative to its save path. Folders in new_path are allowed."""
        await self._request(
            "POST", "torrents/renameFile", data={"hash": hash, "oldPath": old_path, "newPath": new_path}
        )
        return True

    async def export_torrent(self, hash: str) -> bytes:
        """The .torrent file of a torrent whose metadata qBittorrent has, from WebUI API 2.8.14."""
        from app.core.http_client import get_http_client

        for attempt in range(2):
            if not self._cookie:
                await self._login()
            client = await get_http_client()
            response = await self._hold.send(
                client.get,
                f"{self.base_url}/torrents/export",
                params={"hash": hash},
                cookies={"SID": self._cookie} if self._cookie else None,
            )
            if response.status_code == 403 and attempt == 0:
                self._cookie = None
                continue
            response.raise_for_status()
            content = response.content
            if not content or not content.startswith(b"d"):
                raise Exception("qBittorrent did not return a .torrent file")
            return content
        raise Exception("qBittorrent refused the export")

    async def add_torrent_file(
        self, file_bytes: bytes, save_path: str, tags: Optional[List[str]] = None, stopped: bool = True
    ) -> None:
        """
        Add a torrent from .torrent bytes at exactly save_path. Automatic torrent management and
        the incomplete folder are off and the layout is the torrent's own, so qBittorrent never
        moves the files or looks for them anywhere else.
        """
        data = {
            "savepath": save_path,
            "autoTMM": "false",
            "useDownloadPath": "false",
            "contentLayout": "Original",
            "skip_checking": "false",
            "stopCondition": "None",
        }
        if tags:
            data["tags"] = ",".join(tags)
        if stopped:
            data["paused"] = "true"
            data["stopped"] = "true"
        await self._upload_torrent_file(file_bytes, data)

    async def get_torrent_trackers(self, hash: str) -> List[Dict[str, Any]]:
        """Get tracker list and status for a torrent."""
        data = await self._request("GET", "torrents/trackers", data={"hash": hash})
        return data or []

    async def get_piece_states(self, hash: str) -> List[int]:
        """Get piece states (0 = not downloaded, 1 = downloading, 2 = downloaded)."""
        data = await self._request("GET", "torrents/pieceStates", data={"hash": hash})
        return data or []

    async def get_network_interfaces(self) -> List[Dict[str, str]]:
        """List network interfaces qBittorrent can bind to."""
        data = await self._request("GET", "app/networkInterfaceList")
        return data or []

    async def get_network_interface_addresses(self, interface: str) -> List[str]:
        """List addresses for a given network interface."""
        data = await self._request("GET", "app/networkInterfaceAddressList", data={"iface": interface})
        return data or []

    def _parse_torrent(self, data: Dict[str, Any]) -> TorrentInfo:
        """Parse qBittorrent torrent data into TorrentInfo"""
        state = stateFromRaw(data.get("state"))

        tags = data.get("tags", "").split(",") if data.get("tags") else []
        tags = [t.strip() for t in tags if t.strip()]

        raw_state = data.get("state", "")

        return TorrentInfo(
            hash=data.get("hash", ""),
            name=data.get("name", ""),
            state=state,
            progress=data.get("progress", 0.0),
            download_speed=data.get("dlspeed", 0),
            upload_speed=data.get("upspeed", 0),
            downloaded=data.get("downloaded", 0),
            uploaded=data.get("uploaded", 0),
            size=data.get("size", 0),
            seeders=data.get("num_seeds", 0),
            leechers=data.get("num_leechs", 0),
            ratio=data.get("ratio", 0.0),
            eta=data.get("eta") if data.get("eta") != 8640000 else None,
            save_path=data.get("save_path"),
            category=data.get("category"),
            tags=tags,
            added_on=data.get("added_on"),
            completion_on=data.get("completion_on"),
            ratio_limit=data.get("ratio_limit", USE_GLOBAL_LIMIT),
            seeding_time=data.get("seeding_time", 0),
            seeding_time_limit=data.get("seeding_time_limit", USE_GLOBAL_LIMIT),
            inactive_seeding_time_limit=data.get("inactive_seeding_time_limit", USE_GLOBAL_LIMIT),
            force_start=data.get("force_start", False),
            super_seeding=data.get("super_seeding", False),
            sequential_download=data.get("seq_dl", False),
            availability=data.get("availability", 0.0),
            num_complete=data.get("num_complete", 0),
            num_incomplete=data.get("num_incomplete", 0),
            dl_limit=data.get("dl_limit", 0),
            up_limit=data.get("up_limit", 0),
            last_activity=data.get("last_activity"),
            tracker=data.get("tracker") or None,
            raw_state=data.get("state") or None,
        )


# Process-wide client, built from the enabled qBittorrent row of download_clients. Each
# lookup compares the row with the values the client was built from, so every process,
# Celery workers included, rebuilds its client after a settings change and drops it once
# the client is disabled or removed.
qbittorrent_client = None

_CLIENT_ROW_SQL = (
    "SELECT id, host, port, username, encrypted_password, use_ssl, updated_at FROM download_clients "
    "WHERE client_type = 'qbittorrent' AND is_enabled = TRUE ORDER BY is_default DESC, id LIMIT 1"
)


def clientConfig(row) -> Optional[Tuple]:
    """The values of a download_clients row that the client is built from, or None for no row."""
    if row is None:
        return None
    return (
        row["id"],
        row["host"],
        row["port"],
        row["username"],
        row["encrypted_password"],
        row["use_ssl"],
        row["updated_at"],
    )


async def get_qbittorrent_client(conn=None):
    """
    The qBittorrent client for the enabled download client row, or None when none is
    enabled. The cached client is reused while the row is unchanged. When the row cannot be
    read, the cached client is returned as it is. The row is read through conn when the
    caller holds one.
    """
    global qbittorrent_client

    try:
        from app.db import get_pool
        from app.core.security import decrypt_value

        client_row = await (conn if conn is not None else await get_pool()).fetchrow(_CLIENT_ROW_SQL)
    except Exception:
        # Setup not complete or database not ready
        return qbittorrent_client

    config = clientConfig(client_row)
    if qbittorrent_client is not None and getattr(qbittorrent_client, "_builtFrom", None) == config:
        return qbittorrent_client

    qbittorrent_client = None
    if client_row is None:
        return None

    try:
        client = QBittorrentClient(
            host=client_row["host"],
            port=client_row["port"],
            username=client_row["username"],
            password=decrypt_value(client_row["encrypted_password"]),
            use_ssl=client_row["use_ssl"],
        )
    except Exception:
        return None
    client._builtFrom = config
    qbittorrent_client = client
    return qbittorrent_client
