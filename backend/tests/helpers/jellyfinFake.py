"""
An in-memory Jellyfin server for the history import tests.

Item shapes follow responses recorded from a Jellyfin server: BaseItemDto objects with
ProviderIds, Path, RunTimeTicks and a UserData block, paged by StartIndex and Limit with
TotalRecordCount. install replaces app.core.http_client.http_request, so every request the
import sends lands here and is recorded in calls.
"""

import json
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

SERVER_ID = "5f001dfd191941f69c50d6fb6d52592c"
TICKS = 10_000_000


class FakeResponse:
    def __init__(self, status: int, payload: Any = None):
        self.status_code = status
        self.content = b"" if payload is None else json.dumps(payload).encode()
        self._payload = payload

    def json(self):
        return self._payload


def userDto(userId: str, name: str, isAdmin: bool = False) -> Dict[str, Any]:
    return {
        "Name": name,
        "ServerId": SERVER_ID,
        "Id": userId,
        "HasPassword": True,
        "LastActivityDate": "2026-11-26T05:17:24.9457314Z",
        "Configuration": {"PlayDefaultAudioTrack": True},
        "Policy": {"IsAdministrator": isAdmin, "IsHidden": False, "IsDisabled": False},
    }


def userData(itemId: str, played=False, playCount=0, positionSeconds=0.0, lastPlayed: Optional[str] = None):
    data = {
        "PlaybackPositionTicks": int(positionSeconds * TICKS),
        "PlayCount": playCount,
        "IsFavorite": False,
        "Played": played,
        "Key": itemId,
        "ItemId": itemId,
    }
    if lastPlayed:
        data["LastPlayedDate"] = lastPlayed
    return data


def movieDto(itemId: str, name: str, year: int, runtimeSeconds: float, providerIds=None, path=None) -> Dict:
    return {
        "Name": name,
        "ServerId": SERVER_ID,
        "Id": itemId,
        "Container": "mkv",
        "PremiereDate": f"{year}-07-29T00:00:00.0000000Z",
        "Path": path,
        "RunTimeTicks": int(runtimeSeconds * TICKS),
        "ProductionYear": year,
        "ProviderIds": providerIds or {},
        "IsFolder": False,
        "Type": "Movie",
        "VideoType": "VideoFile",
        "LocationType": "FileSystem",
        "MediaType": "Video",
    }


def seriesDto(itemId: str, name: str, year: int, providerIds=None, path=None) -> Dict:
    return {
        "Name": name,
        "ServerId": SERVER_ID,
        "Id": itemId,
        "Path": path,
        "ProductionYear": year,
        "ProviderIds": providerIds or {},
        "IsFolder": True,
        "Type": "Series",
        "LocationType": "FileSystem",
    }


def episodeDto(itemId: str, series: Dict, season: int, number: int, name: str, runtimeSeconds: float, path=None):
    return {
        "Name": name,
        "ServerId": SERVER_ID,
        "Id": itemId,
        "Path": path,
        "RunTimeTicks": int(runtimeSeconds * TICKS),
        "ProductionYear": series["ProductionYear"],
        "IndexNumber": number,
        "ParentIndexNumber": season,
        "ProviderIds": {},
        "IsFolder": False,
        "Type": "Episode",
        "SeriesName": series["Name"],
        "SeriesId": series["Id"],
        "SeasonName": f"Season {season}",
        "LocationType": "FileSystem",
        "MediaType": "Video",
    }


def audioDto(itemId: str, name: str, artist: str, album: str, runtimeSeconds: float, path=None) -> Dict:
    return {
        "Name": name,
        "ServerId": SERVER_ID,
        "Id": itemId,
        "Path": path,
        "RunTimeTicks": int(runtimeSeconds * TICKS),
        "IndexNumber": 1,
        "ProviderIds": {"MusicBrainzTrack": "6b1c8a6f-0000-4000-8000-000000000001"},
        "IsFolder": False,
        "Type": "Audio",
        "Artists": [artist],
        "Album": album,
        "AlbumArtist": artist,
        "LocationType": "FileSystem",
        "MediaType": "Audio",
    }


class FakeJellyfin:
    """
    A Jellyfin server at baseUrl. users maps a user id to its dto, items is the library,
    and history maps a user id to {item id: UserData}. Requests need apiKey or the token a
    password sign-in returned.
    """

    def __init__(self, baseUrl: str, apiKey: str, password: str):
        self.baseUrl = baseUrl
        self.apiKey = apiKey
        self.password = password
        self.users: Dict[str, Dict[str, Any]] = {}
        self.items: Dict[str, Dict[str, Any]] = {}
        self.history: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self.sessions: Dict[str, str] = {}
        self.calls: List[Dict[str, Any]] = []

    def addUser(self, dto: Dict[str, Any]) -> None:
        self.users[dto["Id"]] = dto
        self.history.setdefault(dto["Id"], {})

    def addItem(self, dto: Dict[str, Any]) -> None:
        self.items[dto["Id"]] = dto

    def play(self, userId: str, itemId: str, **data) -> None:
        self.history[userId][itemId] = userData(itemId, **data)

    def install(self, monkeypatch) -> None:
        from app.core import http_client

        monkeypatch.setattr(http_client, "http_request", self.request)

    def _token(self, headers: Dict[str, str]) -> Optional[str]:
        header = headers.get("Authorization", "")
        marker = 'Token="'
        if marker not in header:
            return None
        return header.split(marker, 1)[1].split('"', 1)[0]

    async def request(self, method: str, url: str, headers=None, params=None, json=None, timeout=None, **kwargs):
        parts = urlsplit(url)
        path = parts.path
        self.calls.append({"method": method, "path": path, "params": dict(params or {}), "json": json})
        if not url.startswith(self.baseUrl):
            raise ConnectionError(f"no route to {parts.netloc}")
        token = self._token(headers or {})
        if path == "/System/Info/Public":
            return FakeResponse(200, {"ServerName": "Den", "Version": "10.11.0", "Id": SERVER_ID})
        if path == "/Users/AuthenticateByName" and method == "POST":
            user = next((user for user in self.users.values() if user["Name"] == (json or {}).get("Username")), None)
            if user is None or (json or {}).get("Pw") != self.password:
                return FakeResponse(401)
            sessionToken = f"session-{len(self.sessions) + 1}"
            self.sessions[sessionToken] = user["Id"]
            return FakeResponse(200, {"User": user, "AccessToken": sessionToken, "ServerId": SERVER_ID})
        if token != self.apiKey and token not in self.sessions:
            return FakeResponse(401)
        if path == "/Sessions/Logout" and method == "POST":
            self.sessions.pop(token, None)
            return FakeResponse(204)
        if path == "/Users" and method == "GET":
            if token != self.apiKey and not self.users[self.sessions[token]]["Policy"]["IsAdministrator"]:
                return FakeResponse(403)
            return FakeResponse(200, list(self.users.values()))
        if path == "/Items" and method == "GET":
            return FakeResponse(200, self._items(params or {}))
        return FakeResponse(404)

    def _items(self, params: Dict[str, Any]) -> Dict[str, Any]:
        userId = params.get("userId")
        played = self.history.get(userId, {})
        if params.get("Ids"):
            wanted = params["Ids"].split(",")
            found = [self.items[itemId] for itemId in wanted if itemId in self.items]
            return {"Items": found, "TotalRecordCount": len(found), "StartIndex": 0}
        types = set((params.get("IncludeItemTypes") or "").split(","))
        result = []
        for itemId, item in sorted(self.items.items(), key=lambda pair: pair[1]["Name"]):
            if item["Type"] not in types:
                continue
            data = played.get(itemId) or userData(itemId)
            if params.get("Filters") == "IsPlayed" and not data["Played"]:
                continue
            if params.get("Filters") == "IsResumable" and not data["PlaybackPositionTicks"]:
                continue
            result.append({**item, "UserData": data})
        start = int(params.get("StartIndex") or 0)
        limit = int(params.get("Limit") or len(result) or 1)
        return {"Items": result[start : start + limit], "TotalRecordCount": len(result), "StartIndex": start}
