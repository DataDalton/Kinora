from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Request
from starlette.requests import HTTPConnection

from app.core.passkeys import authenticationOptions, passkeySite
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
import asyncpg
from pydantic import BaseModel, Field
from curl_cffi.requests.errors import RequestsError
import json

from app.db import get_db, requestDb
from app.services.profiles import createDefaultProfile
from app.core.security import (
    checkPassword,
    hashPassword,
    create_access_token,
    create_refresh_token,
    verify_token,
)
from app.core.config import settings
from app.core.forward_auth import detect_forward_auth, loadForwardAuthConfig
from app.core.login_limits import (
    SIGN_UP_DETAIL,
    signUpKey,
    addressKey,
    clearFailures,
    clientAddress,
    recordFailure,
    requireNotLocked,
    requireSharedAddressTurn,
    secondFactorKey,
    usernameKey,
)
from app.core.oidc import (
    buildProvider,
    listProviderIds,
    loadProviderConfig,
    providerConfigKey,
    saveAuthorizationState,
    saveProviderConfig,
    takeAuthorizationState,
)
from app.core.permissions import (
    FIRST_USER_GROUP,
    SELF_REGISTERED_GROUP,
    getUserPermissions,
    getUserGroups,
    userHasPermission,
    getGroupByName,
    assignUserToGroup,
    mediaPermission,
    setUserGroups,
)
from app.schemas.user import (
    User,
    UserCreate,
    UserLogin,
    Token,
    LoginResponse,
    RefreshRequest,
    TwoFactorChallengeRequest,
    OIDCProviderConfig,
    OIDCProviderUpdate,
    OIDCProviderAdmin,
    OIDCProviderPublic,
    OIDCCallbackRequest,
    OIDCCallbackResult,
    UserAuthProvider,
    UserWithPermissions,
    PermissionGroup,
    PasswordChange,
    UserPreferences,
    UserPreferencesUpdate,
    CurrentUser,
    AccountRules,
    UserSessionInfo,
    SessionRevokeResult,
    LogoutRequest,
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
)
from app.core.two_factor import (
    BACKUP_CODE_LENGTH,
    TOTP_CODE_LENGTH,
    LoginSessionError,
    createLoginSession,
    deleteLoginSession,
    openLoginSession,
    recordFailedAttempt,
    verifyTotpOrBackupCode,
)
from app.core import account_links
from app.core.auth_cache import bumpAuthVersion, getCachedAuthState, setCachedAuthUser
from app.core.sessions import (
    createSession,
    isSessionActive,
    listSessions,
    loadSessionOwner,
    parseSessionId,
    revokeSessions,
    revokeUserSessions,
    touchSession,
)

router = APIRouter()
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")
# Reads a bearer token when one is sent, for routes that also serve signed-out visitors.
optional_oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


REGISTRATION_SETTING_KEY = "allow_user_registration"


async def isRegistrationOpen(conn: asyncpg.Connection) -> bool:
    """
    Whether anyone may create an account. It is always open while there are no accounts, so the first
    one can be made. After that it is closed unless an administrator turned it on.
    """
    value = await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", REGISTRATION_SETTING_KEY)
    return value == "true" or not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM users)")


async def closeRegistration(conn: asyncpg.Connection) -> None:
    await conn.execute(
        """
        INSERT INTO app_settings (key, value, value_type, is_encrypted, category, description)
        VALUES ($1, 'false', 'boolean', FALSE, 'system', 'Allow new users to register accounts')
        ON CONFLICT (key) DO UPDATE SET value = 'false', updated_at = NOW()
        """,
        REGISTRATION_SETTING_KEY,
    )


@router.get("/registration-status")
async def get_registration_status(conn: asyncpg.Connection = Depends(get_db)):
    """
    Whether visitors can create their own accounts (public, used by the login, register and settings pages)
    """
    return {"enabled": await isRegistrationOpen(conn)}


@router.get("/account-rules", response_model=AccountRules)
async def get_account_rules():
    """
    Username and password length limits (public, used by the register, profile and settings pages)
    """
    return AccountRules()


async def createSelfServiceUser(
    conn: asyncpg.Connection,
    username: str,
    hashedPassword: Optional[str],
    takenDetail: str,
    markLoggedIn: bool,
    invite: Optional[asyncpg.Record] = None,
) -> asyncpg.Record:
    """
    Create an account for someone signing up by themselves, through the register form or an
    auth provider. The first account joins FIRST_USER_GROUP and closes registration behind it.
    Later accounts need registration to be open, or an invite link, and join
    SELF_REGISTERED_GROUP or the invite's groups. A taken username raises 400 with takenDetail.
    Runs in the caller's transaction, whose lock lets only one account at a time be the first.
    """
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext('kinora:first-account'))")
    isFirstUser = await conn.fetchval("SELECT COUNT(*) FROM users") == 0

    if not isFirstUser and invite is None and not await isRegistrationOpen(conn):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User registration is currently disabled",
        )

    if await conn.fetchval("SELECT id FROM users WHERE username = $1", username):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=takenDetail)

    userRow = await conn.fetchrow(
        """
        INSERT INTO users (username, hashed_password, is_active, last_login_at)
        VALUES ($1, $2, TRUE, CASE WHEN $3 THEN NOW() END)
        RETURNING *
        """,
        username,
        hashedPassword,
        markLoggedIn,
    )

    await createDefaultProfile(conn, userRow["id"], username)
    if invite is not None and invite["group_ids"] and not isFirstUser:
        await setUserGroups(conn, userRow["id"], list(invite["group_ids"]), invite["created_by"])
    else:
        group = await getGroupByName(conn, FIRST_USER_GROUP if isFirstUser else SELF_REGISTERED_GROUP)
        if group:
            await assignUserToGroup(conn, userRow["id"], group["id"])
    if isFirstUser:
        await closeRegistration(conn)

    return userRow


async def get_current_user(
    token: str = Depends(oauth2_scheme),
    request: HTTPConnection = None,
) -> UserWithPermissions:
    """
    The signed-in user. It reads through the connection the request already holds, or else through
    single pool statements, so a handler that takes no connection of its own holds none while it
    waits on other services.
    """
    return await currentUserFrom(token, await requestDb(request))


async def currentUserFrom(token: str, conn) -> UserWithPermissions:
    """
    Get current authenticated user from token with groups and permissions.
    The resolved identity is cached for AUTH_CACHE_TTL and invalidated by version
    bump on any user/group/permission mutation, so the per-request cost is one
    cache read instead of three database queries. A token naming a session (the sid
    claim) is refused once that session is revoked. The session state comes from the
    same cache read. A token without sid is accepted until it expires.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    payload = verify_token(token, "access")
    if payload is None:
        raise credentials_exception

    username = payload.get("sub")
    if username is None:
        raise credentials_exception

    disabled_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Account is disabled",
        headers={"WWW-Authenticate": "Bearer"},
    )

    sessionId = None
    if "sid" in payload:
        sessionId = parseSessionId(payload.get("sid"))
        if sessionId is None:
            raise credentials_exception

    cached, sessionState = await getCachedAuthState(username, sessionId)
    if sessionId is not None:
        if not await isSessionActive(conn, sessionId, payload.get("user_id"), sessionState):
            raise credentials_exception
        await touchSession(conn, sessionId)

    if cached:
        try:
            user = UserWithPermissions.model_validate(cached)
        except Exception:
            # A stale or malformed payload falls through to the database path,
            # which rewrites the cache entry.
            user = None
        if user is not None:
            if not user.isActive:
                raise disabled_exception
            user.sessionId = sessionId
            return user

    user_row = await conn.fetchrow("SELECT * FROM users WHERE username = $1", username)

    if user_row is None:
        raise credentials_exception

    # A deactivated account keeps a valid token until it expires, so the account
    # state has to be enforced here on every request.
    if not user_row["is_active"]:
        raise disabled_exception

    user_data = dict(user_row)
    user_id = user_data["id"]

    # Fetch user's groups
    groups = await getUserGroups(conn, user_id)
    user_data["groups"] = [PermissionGroup(**g) for g in groups]

    # Fetch user's effective permissions
    permissions = await getUserPermissions(conn, user_id)
    user_data["permissions"] = list(permissions)

    user = UserWithPermissions(**user_data)
    await setCachedAuthUser(username, user.model_dump(mode="json"))
    user.sessionId = sessionId
    return user


def require_permission(permission: str):
    """Factory function to create permission-checking dependency."""

    async def dependency(
        current_user: UserWithPermissions = Depends(get_current_user),
    ) -> UserWithPermissions:
        if permission not in current_user.permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission '{permission}' required",
            )
        return current_user

    return dependency


def check_media_permission(current_user, media_type: Optional[str], action: str) -> None:
    """
    Raise 403 unless the user holds the action permission for the media type, such as
    movies.manage or music.download. An unknown media type needs system.admin.
    """
    required = mediaPermission(media_type, action)
    if required not in (getattr(current_user, "permissions", None) or []):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Permission '{required}' required",
        )


def require_media_permission(action: str):
    """Dependency for routes with a media_type path parameter, checking {type}.{action}."""

    async def dependency(
        media_type: str,
        current_user: UserWithPermissions = Depends(get_current_user),
    ) -> UserWithPermissions:
        check_media_permission(current_user, media_type, action)
        return current_user

    return dependency


def require_any_permission(*permissions: str):
    """Factory function requiring any one of multiple permissions."""

    async def dependency(
        current_user: UserWithPermissions = Depends(get_current_user),
    ) -> UserWithPermissions:
        userPermsSet = set(current_user.permissions)
        if not any(p in userPermsSet for p in permissions):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"One of {permissions} required",
            )
        return current_user

    return dependency


class RegisterRequest(UserCreate):
    # The token of an invite link, which allows registering while registration is closed.
    invite: Optional[str] = None


class ResetPasswordRequest(BaseModel):
    token: str
    password: str = Field(..., min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)


INVALID_LINK_DETAIL = "This link is not valid. It may have been used already or expired."


@router.post("/register", response_model=User, status_code=status.HTTP_201_CREATED)
async def register(request: Request, user_data: RegisterRequest, conn: asyncpg.Connection = Depends(get_db)):
    """
    Register a new user. The group assignment is described on createSelfServiceUser. With an
    invite token the account is created even while registration is closed, and the invite is spent.
    One address may create a limited number of accounts in a while.
    """
    signUps = [signUpKey(clientAddress(request))]
    await requireNotLocked(signUps, SIGN_UP_DETAIL)
    invite = None
    if user_data.invite:
        invite = await account_links.findUsable(conn, account_links.INVITE, user_data.invite)
        if invite is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_LINK_DETAIL)
    async with conn.transaction():
        user_row = await createSelfServiceUser(
            conn,
            user_data.username,
            await hashPassword(user_data.password),
            takenDetail="Username already registered",
            markLoggedIn=False,
            invite=invite,
        )
        if invite is not None and not await account_links.spend(conn, invite["id"], user_row["id"]):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_LINK_DETAIL)
    if invite is not None:
        await bumpAuthVersion()
    await recordFailure(signUps)
    return User(**dict(user_row))


@router.get("/invite/{token}")
async def check_invite(token: str, conn: asyncpg.Connection = Depends(get_db)):
    """Whether an invite link can still be used, for the register page."""
    invite = await account_links.findUsable(conn, account_links.INVITE, token)
    if invite is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=INVALID_LINK_DETAIL)
    return {"valid": True, "expiresAt": invite["expires_at"]}


@router.get("/reset-password/{token}")
async def check_reset_link(token: str, conn: asyncpg.Connection = Depends(get_db)):
    """The account a reset link is for, so the page can name it."""
    link = await account_links.findUsable(conn, account_links.RESET, token)
    if link is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=INVALID_LINK_DETAIL)
    username = await conn.fetchval("SELECT username FROM users WHERE id = $1", link["user_id"])
    return {"username": username, "expiresAt": link["expires_at"]}


@router.post("/reset-password")
async def reset_password(body: ResetPasswordRequest, conn: asyncpg.Connection = Depends(get_db)):
    """Set a new password through a reset link. Every device signed in to the account signs out."""
    link = await account_links.findUsable(conn, account_links.RESET, body.token)
    if link is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_LINK_DETAIL)
    async with conn.transaction():
        if not await account_links.spend(conn, link["id"], link["user_id"]):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_LINK_DETAIL)
        await conn.execute(
            "UPDATE users SET hashed_password = $1, updated_at = NOW() WHERE id = $2",
            await hashPassword(body.password),
            link["user_id"],
        )
        await revokeUserSessions(conn, link["user_id"])
    await bumpAuthVersion()
    return {"message": "Password changed. Sign in with the new password."}


def issueTokens(userId: int, username: str, sessionId: Optional[str]) -> Token:
    """A new access and refresh token pair for a user, naming the session in the sid claim."""
    claims = {"sub": username, "user_id": userId}
    if sessionId:
        claims["sid"] = sessionId
    return Token(access_token=create_access_token(data=claims), refresh_token=create_refresh_token(data=claims))


async def signIn(conn: asyncpg.Connection, request: Request, userId: int, username: str) -> Token:
    """Start a session for the requesting device and issue its token pair."""
    sessionId = await createSession(conn, userId, request.headers.get("user-agent"), clientAddress(request))
    return issueTokens(userId, username, sessionId)


async def webauthnCredentialIds(conn: asyncpg.Connection, userId: int) -> List[str]:
    """The hex credential ids of a user's registered security keys."""
    rows = await conn.fetch("SELECT credential_id FROM user_webauthn_credentials WHERE user_id = $1", userId)
    return [row["credential_id"] for row in rows]


@router.post("/login", response_model=LoginResponse)
async def login(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Login with username and password. Returns tokens directly when the account has no second
    factor. Otherwise opens a short sign-in session and returns its token, with security key
    options when a key is registered. Failed attempts count against the username from the client
    address and against the address alone, and a locked counter gets a 429. A shared address is
    throttled instead of locked, as login_limits describes.
    """
    address = clientAddress(request)
    passwordCounters = [usernameKey(form_data.username, address), addressKey(address)]
    await requireNotLocked(passwordCounters)
    await requireSharedAddressTurn(address)

    user_row = await conn.fetchrow("SELECT * FROM users WHERE username = $1", form_data.username)

    if not user_row or not await checkPassword(form_data.password, user_row["hashed_password"]):
        await recordFailure(passwordCounters)
        await requireNotLocked(passwordCounters)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = dict(user_row)

    if not user["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Inactive user",
        )

    totp_enabled = await conn.fetchval(
        "SELECT enabled FROM user_totp WHERE user_id = $1",
        user["id"],
    )
    credentialIds = await webauthnCredentialIds(conn, user["id"])

    if totp_enabled or credentialIds:
        await requireNotLocked([secondFactorKey(user["id"], address)])
        webauthnOptions = None
        webauthnChallenge = None
        if credentialIds:
            rpId, _origin = passkeySite(request)
            webauthnOptions, webauthnChallenge = authenticationOptions(rpId, credentialIds)
        loginToken = await createLoginSession(conn, user["id"], webauthnChallenge)

        return LoginResponse(
            requires_2fa=True,
            totp_enabled=bool(totp_enabled),
            webauthn_enabled=bool(credentialIds),
            login_token=loginToken,
            webauthn_options=webauthnOptions,
            totp_code_length=TOTP_CODE_LENGTH,
            backup_code_length=BACKUP_CODE_LENGTH,
        )

    await conn.execute(
        "UPDATE users SET last_login_at = NOW() WHERE id = $1",
        user["id"],
    )
    await clearFailures([usernameKey(form_data.username, address)])

    tokens = await signIn(conn, request, user["id"], user["username"])
    return LoginResponse(
        requires_2fa=False,
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
    )


async def verifySecurityKey(
    conn: asyncpg.Connection, request: Request, userId: int, credentialJson: dict, challenge: Optional[str]
) -> bool:
    """
    True when a security key assertion answers the challenge of the pending sign-in with one of
    the user's registered keys. The key's signature counter is updated on success.
    """
    if not challenge:
        return False

    from webauthn import verify_authentication_response
    from webauthn.helpers import base64url_to_bytes, parse_authentication_credential_json

    try:
        credential = parse_authentication_credential_json(credentialJson)
        rpId, origin = passkeySite(request)
        stored = await conn.fetchrow(
            "SELECT id, public_key, sign_count FROM user_webauthn_credentials WHERE user_id = $1 AND credential_id = $2",
            userId,
            credential.raw_id.hex(),
        )
        if not stored:
            return False
        verification = verify_authentication_response(
            credential=credential,
            expected_challenge=base64url_to_bytes(challenge),
            expected_rp_id=rpId,
            expected_origin=origin,
            credential_public_key=bytes.fromhex(stored["public_key"]),
            credential_current_sign_count=stored["sign_count"],
        )
    except Exception:
        return False

    await conn.execute(
        "UPDATE user_webauthn_credentials SET sign_count = $1, last_used_at = NOW() WHERE id = $2",
        verification.new_sign_count,
        stored["id"],
    )
    return True


@router.post("/verify-2fa", response_model=Token)
async def verify_two_factor(
    challenge_data: TwoFactorChallengeRequest, request: Request, conn: asyncpg.Connection = Depends(get_db)
):
    """
    Finish a sign-in with an authenticator code, a backup code or a security key. The login
    token from /auth/login must be sent back. The session expires after LOGIN_SESSION_TTL and
    closes after LOGIN_SESSION_MAX_ATTEMPTS wrong answers. Wrong answers also count against the
    account and the username from the client address across sign-ins, and against the address
    alone, until a sign-in succeeds. A locked counter gets a 429.
    """
    address = clientAddress(request)
    signInCounters = [usernameKey(challenge_data.username, address), addressKey(address)]
    await requireNotLocked(signInCounters)
    await requireSharedAddressTurn(address)

    user_row = await conn.fetchrow("SELECT * FROM users WHERE username = $1", challenge_data.username)
    if not user_row or not user_row["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="No pending sign-in. Please sign in again."
        )
    user = dict(user_row)
    secondFactorCounter = secondFactorKey(user["id"], address)
    await requireNotLocked([secondFactorCounter])

    # The session row stays locked from the token check to the attempt count, so parallel
    # guesses cannot share one attempt.
    async with conn.transaction():
        try:
            session = await openLoginSession(conn, user["id"], challenge_data.login_token)
        except LoginSessionError as e:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(e))

        verified = False
        if challenge_data.code:
            verified = await verifyTotpOrBackupCode(conn, user["id"], challenge_data.code, consumeBackupCode=True)
        elif challenge_data.credential:
            verified = await verifySecurityKey(
                conn, request, user["id"], challenge_data.credential, session.get("webauthnChallenge")
            )

        if verified:
            await deleteLoginSession(conn, user["id"])
            await conn.execute("UPDATE users SET last_login_at = NOW() WHERE id = $1", user["id"])
        else:
            remaining = await recordFailedAttempt(conn, user["id"], session)

    if not verified:
        await recordFailure([secondFactorCounter, *signInCounters])
        await requireNotLocked([secondFactorCounter, *signInCounters])
        detail = (
            "Invalid 2FA code or credential" if remaining > 0 else "Too many failed attempts. Please sign in again."
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)

    await clearFailures([secondFactorCounter, signInCounters[0]])
    return await signIn(conn, request, user["id"], user["username"])


@router.post("/refresh", response_model=Token)
async def refresh_tokens(body: RefreshRequest, request: Request, conn: asyncpg.Connection = Depends(get_db)):
    """
    Exchange a refresh token for a new token pair in the same session. Refused when the token is
    not a valid refresh token, its account no longer exists or is disabled, or its session was
    revoked. A token issued without a session gets a new one.
    """
    refused = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    payload = verify_token(body.refresh_token, "refresh")
    if payload is None or not payload.get("sub"):
        raise refused

    user_row = await conn.fetchrow("SELECT id, username, is_active FROM users WHERE username = $1", payload["sub"])
    if user_row is None or not user_row["is_active"] or user_row["id"] != payload.get("user_id"):
        raise refused

    if "sid" not in payload:
        return await signIn(conn, request, user_row["id"], user_row["username"])

    sessionId = parseSessionId(payload.get("sid"))
    owner = await loadSessionOwner(conn, sessionId) if sessionId else None
    if owner is None or owner["revoked"] or owner["userId"] != user_row["id"]:
        raise refused
    await conn.execute("UPDATE user_sessions SET last_seen_at = NOW() WHERE id = $1", sessionId)
    return issueTokens(user_row["id"], user_row["username"], sessionId)


async def providerEmail(conn: asyncpg.Connection, userId: int) -> Optional[str]:
    """The email address in the metadata of the user's most recently used sign-in provider."""
    rows = await conn.fetch(
        "SELECT provider_metadata FROM user_auth_providers WHERE user_id = $1 ORDER BY last_used_at DESC NULLS LAST",
        userId,
    )
    for row in rows:
        metadata = row["provider_metadata"]
        if isinstance(metadata, str):
            try:
                metadata = json.loads(metadata)
            except json.JSONDecodeError:
                metadata = None
        email = metadata.get("email") if isinstance(metadata, dict) else None
        if isinstance(email, str) and email.strip():
            return email.strip()
    return None


@router.get("/me", response_model=CurrentUser)
async def get_current_user_info(
    current_user: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Get current user information including groups, permissions, the request capabilities
    derived from them, the media type to permission prefix map and the email a linked sign-in
    provider reported
    """
    return CurrentUser.fromUser(current_user, email=await providerEmail(conn, current_user.id))


@router.get("/me/preferences", response_model=UserPreferences)
async def get_my_preferences(
    current_user: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Get the current user's preferences, with defaults filled in for keys never set
    """
    stored = await conn.fetchval("SELECT preferences FROM users WHERE id = $1", current_user.id)
    return UserPreferences(**(stored or {}))


@router.patch("/me/preferences", response_model=UserPreferences)
async def update_my_preferences(
    update: UserPreferencesUpdate,
    current_user: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Merge the sent fields into the current user's preferences and return the result
    """
    changes = update.model_dump(exclude_none=True)
    stored = await conn.fetchval(
        "UPDATE users SET preferences = preferences || $2::jsonb, updated_at = NOW() WHERE id = $1 RETURNING preferences",
        current_user.id,
        changes,
    )
    return UserPreferences(**(stored or {}))


# Helper functions for SSO/OIDC


async def get_or_create_user_from_provider(
    conn: asyncpg.Connection,
    provider_type: str,
    provider_name: str,
    provider_subject: str,
    username: str,
    metadata: dict = None,
) -> tuple[User, bool]:
    """
    Get or create user from auth provider. A new user is created by createSelfServiceUser.
    Returns tuple of (User, is_new_user)
    """
    auth_provider = await conn.fetchrow(
        """
        SELECT user_id FROM user_auth_providers
        WHERE provider_type = $1 AND provider_name = $2 AND provider_subject = $3
        """,
        provider_type,
        provider_name,
        provider_subject,
    )

    if auth_provider:
        user_row = await conn.fetchrow("SELECT * FROM users WHERE id = $1", auth_provider["user_id"])

        await conn.execute(
            """
            UPDATE user_auth_providers
            SET last_used_at = NOW()
            WHERE provider_type = $1 AND provider_name = $2 AND provider_subject = $3
            """,
            provider_type,
            provider_name,
            provider_subject,
        )

        await conn.execute("UPDATE users SET last_login_at = NOW() WHERE id = $1", auth_provider["user_id"])

        return User(**dict(user_row)), False

    user_row = await createSelfServiceUser(
        conn,
        username,
        None,
        takenDetail=f"Username '{username}' is already taken. Please link this provider to your existing account.",
        markLoggedIn=True,
    )

    userId = user_row["id"]

    await conn.execute(
        """
        INSERT INTO user_auth_providers
        (user_id, provider_type, provider_name, provider_subject, provider_username, provider_metadata)
        VALUES ($1, $2, $3, $4, $5, $6)
        """,
        userId,
        provider_type,
        provider_name,
        provider_subject,
        username,
        metadata or None,
    )

    return User(**dict(user_row)), True


# Forward Auth endpoints


@router.post("/forward-auth", response_model=Token)
async def forward_auth_login(request: Request, conn: asyncpg.Connection = Depends(get_db)):
    """
    Sign in from Authelia or Authentik headers. Refused unless forward auth is enabled and the
    request comes straight from a trusted proxy.
    """
    enabled, trustedRanges = await loadForwardAuthConfig(conn)
    if not enabled:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Forward authentication is not enabled",
        )

    forward_auth_data = detect_forward_auth(request, trustedRanges)

    if not forward_auth_data:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No valid forward authentication headers detected",
        )

    user, is_new = await get_or_create_user_from_provider(
        conn,
        forward_auth_data["provider_type"],
        forward_auth_data["provider_name"],
        forward_auth_data["username"],
        forward_auth_data["username"],
        forward_auth_data.get("metadata"),
    )

    if not user.isActive:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Inactive user")

    return await signIn(conn, request, user.id, user.username)


# OIDC Provider Management (Admin only)


async def require_admin(
    current_user: UserWithPermissions = Depends(get_current_user),
) -> UserWithPermissions:
    """
    Dependency to require 'system.admin' permission
    """
    if "system.admin" not in current_user.permissions:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator privileges required",
        )
    return current_user


@router.get("/oidc/providers", response_model=List[OIDCProviderPublic])
async def list_oidc_providers(conn: asyncpg.Connection = Depends(get_db)):
    """
    List all enabled OIDC providers (public endpoint for login page)
    """
    providers = []
    for providerId in await listProviderIds(conn):
        config = await loadProviderConfig(conn, providerId)
        if config and config.get("enabled", True):
            providers.append(
                OIDCProviderPublic(
                    id=providerId,
                    name=config.get("name") or f"Provider {providerId}",
                    enabled=True,
                    button_text=config.get("button_text"),
                )
            )
    return providers


def adminView(providerId: int, config: Optional[dict]) -> OIDCProviderAdmin:
    """
    A provider as the admin list shows it, without its client secret. A config that cannot be
    decrypted is listed disabled with empty fields, so it can be filled in again or deleted.
    """
    config = config or {}
    return OIDCProviderAdmin(
        id=providerId,
        name=config.get("name") or f"Provider {providerId}",
        provider_url=config.get("provider_url") or "",
        client_id=config.get("client_id") or "",
        has_client_secret=bool(config.get("client_secret")),
        redirect_uri=config.get("redirect_uri") or "",
        scopes=config.get("scopes") or "openid profile",
        enabled=bool(config) and bool(config.get("enabled", True)),
        button_text=config.get("button_text"),
    )


@router.get("/oidc/providers/admin", response_model=List[OIDCProviderAdmin])
async def list_oidc_providers_admin(
    conn: asyncpg.Connection = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    List every OIDC provider with its configuration and no client secret (admin only)
    """
    return [
        adminView(providerId, await loadProviderConfig(conn, providerId)) for providerId in await listProviderIds(conn)
    ]


@router.post("/oidc/providers", response_model=OIDCProviderAdmin)
async def create_oidc_provider(
    config: OIDCProviderConfig,
    conn: asyncpg.Connection = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    Create a new OIDC provider (admin only)
    """
    existingIds = await listProviderIds(conn)
    next_id = (max(existingIds) if existingIds else 0) + 1
    config_dict = config.model_dump(exclude={"id"})
    await saveProviderConfig(conn, next_id, config_dict)
    return adminView(next_id, config_dict)


@router.put("/oidc/providers/{provider_id}", response_model=OIDCProviderAdmin)
async def update_oidc_provider(
    provider_id: int,
    config: OIDCProviderUpdate,
    conn: asyncpg.Connection = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    Update an OIDC provider (admin only). An empty client secret keeps the stored one.
    """
    exists = await conn.fetchval("SELECT 1 FROM app_settings WHERE key = $1", providerConfigKey(provider_id))
    if not exists:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="OIDC provider not found",
        )

    config_dict = config.model_dump(exclude={"id"})
    if not config_dict["client_secret"]:
        stored = await loadProviderConfig(conn, provider_id)
        config_dict["client_secret"] = (stored or {}).get("client_secret") or ""
    if not config_dict["client_secret"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Enter the client secret")

    await saveProviderConfig(conn, provider_id, config_dict)
    return adminView(provider_id, config_dict)


@router.delete("/oidc/providers/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_oidc_provider(
    provider_id: int,
    conn: asyncpg.Connection = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    Delete an OIDC provider (admin only)
    """
    result = await conn.execute(
        """
        DELETE FROM app_settings
        WHERE key = $1 AND category = 'oidc_provider'
        """,
        providerConfigKey(provider_id),
    )

    if result == "DELETE 0":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="OIDC provider not found",
        )


# OIDC Authentication Flow


async def enabledProviderConfig(conn: asyncpg.Connection, providerId: int) -> dict:
    """A provider's config, raising 404 when it is missing and 400 when it is disabled."""
    config = await loadProviderConfig(conn, providerId)
    if not config:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="OIDC provider not found",
        )
    if not config.get("enabled", True):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OIDC provider is disabled",
        )
    return config


async def startAuthorization(conn: asyncpg.Connection, providerId: int, linkUserId: Optional[int]) -> dict:
    """The provider's authorization URL with a new state remembered for the callback."""
    config = await enabledProviderConfig(conn, providerId)
    try:
        auth_url, state = await buildProvider(config).generate_authorization_url()
    except (RequestsError, ValueError) as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Could not reach the OIDC provider: {str(e)}",
        )
    await saveAuthorizationState(conn, state, providerId, linkUserId)
    return {"authorization_url": auth_url, "state": state}


@router.get("/oidc/authorize/{provider_id}")
async def oidc_authorize(
    provider_id: int,
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Get OIDC authorization URL for provider
    """
    return await startAuthorization(conn, provider_id, None)


async def optionalCurrentUser(
    token: Optional[str] = Depends(optional_oauth2_scheme),
    request: HTTPConnection = None,
) -> Optional[UserWithPermissions]:
    """
    The signed-in user when a valid bearer token is sent, otherwise None. A database connection
    is taken only when a token is sent, so requests proven by a stream link, such as progress
    beacons, never wait for one.
    """
    if not token:
        return None
    try:
        return await currentUserFrom(token, await requestDb(request))
    except HTTPException:
        return None


@router.post("/oidc/callback", response_model=OIDCCallbackResult)
async def oidc_callback(
    callback_data: OIDCCallbackRequest,
    request: Request,
    conn: asyncpg.Connection = Depends(get_db),
    current_user: Optional[UserWithPermissions] = Depends(optionalCurrentUser),
):
    """
    Handle OIDC callback with authorization code. The state names the provider. A state
    started by POST /auth/me/link-provider links the verified identity to the account that
    started it, and the callback must be made signed in as that account.
    """
    pending = await takeAuthorizationState(conn, callback_data.state)
    if not pending:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired state parameter",
        )

    linkUserId = pending["linkUserId"]
    if linkUserId is not None and (current_user is None or current_user.id != linkUserId):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sign in to the account that started linking to finish it",
        )

    config = await enabledProviderConfig(conn, pending["providerId"])
    provider = buildProvider(config)

    try:
        tokens = await provider.exchange_code_for_tokens(callback_data.code)
    except (RequestsError, ValueError) as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to exchange code for tokens: {str(e)}",
        )

    id_token = tokens.get("id_token")
    if not id_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No ID token received from provider",
        )

    claims = await provider.verify_id_token(id_token)
    if not claims:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid ID token",
        )

    subject = claims.get("sub")
    username = claims.get("preferred_username") or claims.get("email") or subject
    if not subject or not username:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing required claims in ID token",
        )

    if linkUserId is not None:
        await linkProviderIdentity(conn, linkUserId, config["name"], subject, username, claims)
        return OIDCCallbackResult(linked=True)

    user, is_new = await get_or_create_user_from_provider(
        conn,
        "oidc",
        config["name"],
        subject,
        username,
        claims,
    )
    if not user.isActive:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Inactive user")

    signedIn = await signIn(conn, request, user.id, user.username)
    return OIDCCallbackResult(access_token=signedIn.access_token, refresh_token=signedIn.refresh_token)


async def linkProviderIdentity(
    conn: asyncpg.Connection, userId: int, providerName: str, subject: str, username: str, claims: dict
) -> None:
    """Link an identity the provider verified to an account, refusing one linked already."""
    existing = await conn.fetchval(
        """
        SELECT user_id FROM user_auth_providers
        WHERE provider_type = 'oidc' AND provider_name = $1 AND provider_subject = $2
        """,
        providerName,
        subject,
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "This provider is already linked to your account"
                if existing == userId
                else "This provider is already linked to another account"
            ),
        )

    await conn.execute(
        """
        INSERT INTO user_auth_providers
        (user_id, provider_type, provider_name, provider_subject, provider_username, provider_metadata)
        VALUES ($1, 'oidc', $2, $3, $4, $5)
        """,
        userId,
        providerName,
        subject,
        username,
        claims,
    )


# Account Linking


@router.get("/me/auth-providers", response_model=List[UserAuthProvider])
async def list_user_auth_providers(
    conn: asyncpg.Connection = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    List all auth providers linked to current user
    """
    providers = await conn.fetch("SELECT * FROM user_auth_providers WHERE user_id = $1", current_user.id)

    return [UserAuthProvider(**dict(p)) for p in providers]


@router.post("/me/link-provider/{provider_id}")
async def start_link_auth_provider(
    provider_id: int,
    conn: asyncpg.Connection = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Start linking an OIDC provider to the current account. Returns the provider's authorization
    URL. The identity is linked when the provider redirects back and the callback is made
    signed in as this account.
    """
    return await startAuthorization(conn, provider_id, current_user.id)


@router.delete("/me/auth-providers/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
async def unlink_auth_provider(
    provider_id: int,
    conn: asyncpg.Connection = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Unlink an auth provider from current user account
    """
    provider = await conn.fetchrow(
        "SELECT * FROM user_auth_providers WHERE id = $1 AND user_id = $2",
        provider_id,
        current_user.id,
    )

    if not provider:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Auth provider not found",
        )

    has_password = await conn.fetchval(
        "SELECT hashed_password IS NOT NULL FROM users WHERE id = $1",
        current_user.id,
    )

    linked_providers_count = await conn.fetchval(
        "SELECT COUNT(*) FROM user_auth_providers WHERE user_id = $1",
        current_user.id,
    )

    if not has_password and linked_providers_count <= 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot unlink last authentication method. Set a password first.",
        )

    await conn.execute(
        "DELETE FROM user_auth_providers WHERE id = $1",
        provider_id,
    )


# Password Management


@router.post("/change-password", status_code=status.HTTP_200_OK)
async def change_password(
    password_data: PasswordChange,
    conn: asyncpg.Connection = Depends(get_db),
    current_user: UserWithPermissions = Depends(get_current_user),
):
    """
    Change current user's password. Requires users.password.self permission and current password verification.
    """
    if "users.password.self" not in current_user.permissions:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'users.password.self' required to change your password",
        )

    user_row = await conn.fetchrow(
        "SELECT hashed_password FROM users WHERE id = $1",
        current_user.id,
    )

    if not user_row or not user_row["hashed_password"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot change password for SSO-only accounts. Set a password first.",
        )

    if not await checkPassword(password_data.currentPassword, user_row["hashed_password"]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )

    new_hashed_password = await hashPassword(password_data.newPassword)

    await conn.execute(
        "UPDATE users SET hashed_password = $1, updated_at = NOW() WHERE id = $2",
        new_hashed_password,
        current_user.id,
    )
    # Every other device signs in again with the new password. This device stays signed in.
    await revokeUserSessions(conn, current_user.id, exceptSessionId=current_user.sessionId)

    return {"message": "Password changed successfully"}


# Signed-in devices


def sessionInfos(sessions: List[dict], currentSessionId: Optional[str]) -> List[UserSessionInfo]:
    """Session rows as the devices list shows them, flagging the one the request came from."""
    return [UserSessionInfo(**session, current=session["id"] == currentSessionId) for session in sessions]


@router.get("/sessions", response_model=List[UserSessionInfo])
async def list_my_sessions(
    conn: asyncpg.Connection = Depends(get_db),
    current_user: UserWithPermissions = Depends(get_current_user),
):
    """
    The devices signed in to the current account, most recently active first, with the one
    making this request flagged as current
    """
    return sessionInfos(await listSessions(conn, current_user.id), current_user.sessionId)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_my_session(
    session_id: str,
    conn: asyncpg.Connection = Depends(get_db),
    current_user: UserWithPermissions = Depends(get_current_user),
):
    """
    Sign out one device of the current account. Its tokens stop working at once.
    """
    sessionId = parseSessionId(session_id)
    owner = await loadSessionOwner(conn, sessionId) if sessionId else None
    if owner is None or owner["userId"] != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    await revokeSessions(conn, [sessionId])


@router.post("/sessions/revoke-others", response_model=SessionRevokeResult)
async def revoke_my_other_sessions(
    conn: asyncpg.Connection = Depends(get_db),
    current_user: UserWithPermissions = Depends(get_current_user),
):
    """
    Sign out every device of the current account except the one making this request
    """
    revoked = await revokeUserSessions(conn, current_user.id, exceptSessionId=current_user.sessionId)
    return SessionRevokeResult(revoked=len(revoked))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    body: Optional[LogoutRequest] = None,
    conn: asyncpg.Connection = Depends(get_db),
    current_user: Optional[UserWithPermissions] = Depends(optionalCurrentUser),
):
    """
    End the session of this device. The session comes from the access token, or from the
    refresh token in the body when the access token has expired. Always answers 204, so a
    sign-out that finds nothing to end still lets the client clear its tokens.
    """
    sessionId = current_user.sessionId if current_user else None
    if sessionId is None and body and body.refresh_token:
        payload = verify_token(body.refresh_token, "refresh")
        candidate = parseSessionId(payload.get("sid")) if payload else None
        owner = await loadSessionOwner(conn, candidate) if candidate else None
        if owner is not None and owner["userId"] == payload.get("user_id"):
            sessionId = candidate
    if sessionId:
        await revokeSessions(conn, [sessionId])
