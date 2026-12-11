"""
Delivery of watch party messages.

Members with accounts get party messages over their own realtime socket, addressed to their
account through the realtime manager. Every message names its partyId, and a page that is
not showing that party ignores it.

Guests have no account, so each API process keeps its own guest sockets here, by party and
guest member id. Messages for guests go out on the PARTY_CHANNEL Dragonfly channel and every
process that holds guest sockets forwards them, the way the realtime manager does for
accounts. A process subscribes once it holds its first guest socket. An envelope with close
names guests whose sockets are closed at once in every process, for a removed guest or a
party that ended. Without Dragonfly an envelope reaches the sockets of the sending process.
"""

import asyncio
import json
import logging
from typing import Any, Dict, Iterable, List, Optional, Set

from app.core.cache import getCacheClient

logger = logging.getLogger(__name__)

PARTY_CHANNEL = "kinora:party:messages"
RESUBSCRIBE_DELAY_SECONDS = 5
SEND_TIMEOUT_SECONDS = 10
CLOSE_CODE_REMOVED = 4001
CLOSE_CODE_ENDED = 4002


class PartyHub:
    def __init__(self):
        # partyId to guest member id to the sockets that guest holds in this process.
        self.guests: Dict[int, Dict[int, Set[Any]]] = {}
        self.listener: Optional[asyncio.Task] = None

    def attach(self, partyId: int, memberId: int, websocket) -> None:
        self.guests.setdefault(partyId, {}).setdefault(memberId, set()).add(websocket)
        self.ensureListener()

    def detach(self, partyId: int, memberId: int, websocket) -> None:
        members = self.guests.get(partyId)
        if not members:
            return
        sockets = members.get(memberId)
        if sockets is not None:
            sockets.discard(websocket)
            if not sockets:
                del members[memberId]
        if not members:
            del self.guests[partyId]

    def guestSockets(self, partyId: int, memberIds: Optional[Iterable[int]] = None) -> List[Any]:
        members = self.guests.get(partyId) or {}
        wanted = members.keys() if memberIds is None else [memberId for memberId in memberIds if memberId in members]
        return [socket for memberId in list(wanted) for socket in list(members.get(memberId) or ())]

    def ensureListener(self) -> None:
        if self.listener is not None and not self.listener.done():
            return
        try:
            self.listener = asyncio.get_running_loop().create_task(self.listen())
        except RuntimeError:
            self.listener = None

    async def deliverLocal(self, envelope: Dict[str, Any]) -> int:
        """Act on one envelope for the guest sockets of this process. Returns the number of sockets reached."""
        partyId = envelope.get("partyId")
        if not isinstance(partyId, int):
            return 0
        close = envelope.get("close")
        if close is not None:
            memberIds = None if close == "all" else [int(value) for value in close]
            reason = str(envelope.get("reason") or "")
            code = CLOSE_CODE_ENDED if close == "all" else CLOSE_CODE_REMOVED
            sockets = self.guestSockets(partyId, memberIds)
            message = envelope.get("message")
            for socket in sockets:
                if isinstance(message, dict):
                    await self._send(socket, json.dumps(message))
                try:
                    await socket.close(code=code, reason=reason[:120])
                except Exception as error:
                    logger.debug(f"A party guest socket was already closed. {error}")
            for memberId in memberIds if memberIds is not None else list((self.guests.get(partyId) or {}).keys()):
                (self.guests.get(partyId) or {}).pop(memberId, None)
            if partyId in self.guests and not self.guests[partyId]:
                del self.guests[partyId]
            return len(sockets)
        message = envelope.get("message")
        if not isinstance(message, dict):
            return 0
        target = envelope.get("memberId")
        sockets = self.guestSockets(partyId, [int(target)] if target is not None else None)
        text = json.dumps(message)
        results = await asyncio.gather(*(self._send(socket, text) for socket in sockets))
        return sum(1 for sent in results if sent)

    @staticmethod
    async def _send(socket, text: str) -> bool:
        try:
            await asyncio.wait_for(socket.send_text(text), SEND_TIMEOUT_SECONDS)
            return True
        except Exception as error:
            logger.debug(f"Could not send to a party guest socket. {error}")
            return False

    async def publish(self, envelope: Dict[str, Any]) -> None:
        try:
            client = await getCacheClient()
            if client is not None:
                await client.publish(PARTY_CHANNEL, json.dumps(envelope))
                return
        except Exception as error:
            logger.debug(f"Party publish failed, delivering to this process only. {error}")
        await self.deliverLocal(envelope)

    async def listen(self) -> None:
        """Forward every envelope on PARTY_CHANNEL to this process's guest sockets until cancelled."""
        while True:
            pubsub = None
            try:
                client = await getCacheClient()
                if client is None:
                    await asyncio.sleep(RESUBSCRIBE_DELAY_SECONDS)
                    continue
                pubsub = client.pubsub()
                await pubsub.subscribe(PARTY_CHANNEL)
                async for item in pubsub.listen():
                    if item.get("type") != "message":
                        continue
                    try:
                        envelope = json.loads(item["data"])
                    except TypeError, ValueError:
                        continue
                    if isinstance(envelope, dict):
                        await self.deliverLocal(envelope)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning(f"Party subscription to Dragonfly dropped, subscribing again. {error}")
                await asyncio.sleep(RESUBSCRIBE_DELAY_SECONDS)
            finally:
                if pubsub is not None:
                    try:
                        await pubsub.aclose()
                    except Exception:
                        pass


partyHub = PartyHub()


async def toParty(conn, partyId: int, message: Dict[str, Any]) -> None:
    """Send a message to every member and guest of a party."""
    from app.core.webtransport import webtransport_manager
    from app.services.watch_party.parties import memberUserIds

    message = {**message, "partyId": partyId}
    for userId in await memberUserIds(conn, partyId):
        await webtransport_manager.send_to_user(userId, message)
    await partyHub.publish({"partyId": partyId, "message": message})


async def toMembers(conn, partyId: int, message: Dict[str, Any]) -> None:
    """Send a message to the members with accounts only, for what guests may not see."""
    from app.core.webtransport import webtransport_manager
    from app.services.watch_party.parties import memberUserIds

    message = {**message, "partyId": partyId}
    for userId in await memberUserIds(conn, partyId):
        await webtransport_manager.send_to_user(userId, message)


async def toGuests(partyId: int, message: Dict[str, Any]) -> None:
    """Send a message to every guest of a party in every process."""
    await partyHub.publish({"partyId": partyId, "message": {**message, "partyId": partyId}})


async def toUser(userId: int, partyId: int, message: Dict[str, Any]) -> None:
    from app.core.webtransport import webtransport_manager

    await webtransport_manager.send_to_user(userId, {**message, "partyId": partyId})


async def closeGuests(partyId: int, memberIds, reason: str, message: Optional[Dict[str, Any]] = None) -> None:
    """Close the sockets of the named guests, or of every guest with "all", in every process."""
    envelope: Dict[str, Any] = {"partyId": partyId, "close": memberIds, "reason": reason}
    if message is not None:
        envelope["message"] = {**message, "partyId": partyId}
    await partyHub.publish(envelope)
