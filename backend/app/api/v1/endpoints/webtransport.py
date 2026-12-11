import json

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from app.core.webtransport import webtransport_manager
from app.api.v1.endpoints.auth import get_current_user
from app.schemas.user import User
from app.services.remote.messages import handleDeviceMessage, isDeviceMessage
from app.services.watch_party.messages import handleMemberMessage, isPartyMessage

router = APIRouter()

# Client messages longer than this are dropped unread.
MAX_CLIENT_MESSAGE_BYTES = 16384


@router.websocket("/stream")
async def webtransport_endpoint(websocket: WebSocket):
    """
    WebTransport endpoint for real-time updates

    Note: This is a WebSocket fallback for development
    In production with HTTP/3, this will be replaced with native WebTransport
    """
    await websocket.accept()

    # Get user from token in query params
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=1008, reason="Missing authentication token")
        return

    try:
        # Validate token and get user
        from app.core.security import verify_token

        payload = verify_token(token, "access")
        if not payload:
            await websocket.close(code=1008, reason="Invalid token")
            return

        user_id = payload.get("user_id")
        if not user_id:
            await websocket.close(code=1008, reason="Invalid token payload")
            return

        # A token naming a sign-in session is refused once that session is revoked.
        authSessionId = None
        if "sid" in payload:
            from app.core.auth_cache import getCachedAuthState
            from app.core.sessions import isSessionActive, parseSessionId
            from app.db.connection import getConnection

            authSessionId = parseSessionId(payload.get("sid"))
            if authSessionId is None:
                await websocket.close(code=1008, reason="Invalid token payload")
                return
            _, sessionState = await getCachedAuthState(payload.get("sub") or "", authSessionId)
            async with getConnection() as conn:
                if not await isSessionActive(conn, authSessionId, user_id, sessionState):
                    await websocket.close(code=1008, reason="Signed out")
                    return

        # Generate session ID
        import uuid

        session_id = str(uuid.uuid4())

        # Register the session. connect closes the socket itself when the account is disabled.
        if not await webtransport_manager.connect(session_id, user_id, websocket, authSessionId):
            return

        try:
            # Keep connection alive and listen for messages
            while True:
                data = await websocket.receive_text()
                if data == "ping":
                    await websocket.send_text("pong")
                    continue
                # Play-on device and watch party messages arrive as JSON objects. Anything else is ignored.
                if len(data) > MAX_CLIENT_MESSAGE_BYTES:
                    continue
                try:
                    message = json.loads(data)
                except ValueError:
                    continue
                if isDeviceMessage(message):
                    await handleDeviceMessage(webtransport_manager, session_id, websocket, message)
                elif isPartyMessage(message):
                    await handleMemberMessage(webtransport_manager, session_id, websocket, message)

        except WebSocketDisconnect:
            pass
        finally:
            await webtransport_manager.disconnect(session_id)

    except Exception as e:
        print(f"WebTransport error: {e}")
        await websocket.close(code=1011, reason="Internal server error")
