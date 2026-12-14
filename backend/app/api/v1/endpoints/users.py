import asyncio
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
import asyncpg
from pydantic import BaseModel, Field

from app.db import get_db
from app.services.profiles import createDefaultProfile
from app.services.playback import screenshots
from app.core.security import get_password_hash
from app.api.v1.endpoints.auth import (
    get_current_user,
    require_permission,
    UserWithPermissions,
)
from app.core import account_links
from app.core.auth_cache import bumpAuthVersion
from app.core.sessions import listSessions, loadSessionOwner, parseSessionId, revokeSessions, revokeUserSessions
from app.core.permissions import (
    ADMIN_PERMISSION,
    PERMISSION_HIERARCHY,
    countAdminUsers,
    expandPermissions,
    getUserGroups,
    getUserPermissions,
    groupsGrantAdmin,
    setUserGroups,
    validateGroupIds,
    isUserAdmin,
)
from app.schemas.user import (
    UserAdminCreate,
    UserAdminUpdate,
    UserPasswordReset,
    UserGroupsUpdate,
    UserWithPermissions as UserWithPermissionsSchema,
    UserPermissionsResponse,
    PermissionGroup,
    UserSessionInfo,
    SessionRevokeResult,
)

router = APIRouter()


class InviteCreate(BaseModel):
    groupIds: List[int] = Field(default_factory=list)
    hours: int = account_links.DEFAULT_INVITE_HOURS
    note: Optional[str] = Field(None, max_length=200)


async def buildUserWithGroups(conn: asyncpg.Connection, userRow: dict) -> dict:
    """Build user dict with groups and permissions"""
    userData = dict(userRow)
    userId = userData["id"]

    # Fetch user's groups
    groups = await getUserGroups(conn, userId)
    userData["groups"] = [PermissionGroup(**g) for g in groups]

    # Fetch user's effective permissions
    permissions = await getUserPermissions(conn, userId)
    userData["permissions"] = list(permissions)

    return userData


async def guardAdminAccount(conn: asyncpg.Connection, currentUser: UserWithPermissions, targetUserId: int) -> None:
    """Raise 403 when a caller without ADMIN_PERMISSION changes an administrator's account."""
    if ADMIN_PERMISSION not in currentUser.permissions and await isUserAdmin(conn, targetUserId):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can change an administrator account",
        )


async def guardGroupAssignment(
    conn: asyncpg.Connection, currentUser: UserWithPermissions, targetUserId: Optional[int], groupIds: List[int]
) -> None:
    """
    Raise 403 when a caller without ADMIN_PERMISSION assigns a group that grants it, and 400
    when an administrator's new groups would leave no active administrator. A caller also
    cannot take away their own administrator rights.
    """
    grantsAdmin = await groupsGrantAdmin(conn, groupIds)
    if grantsAdmin and ADMIN_PERMISSION not in currentUser.permissions:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can assign a group that grants administrator access",
        )
    if targetUserId is None or grantsAdmin or not await isUserAdmin(conn, targetUserId):
        return
    if targetUserId == currentUser.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot remove your own administrator privileges"
        )
    if await countAdminUsers(conn, excludeUserId=targetUserId) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot remove the last administrator")


@router.get("/", response_model=List[UserWithPermissionsSchema])
async def listUsers(
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.users")),
):
    """
    List all users with their groups.
    Requires system.users permission.
    """
    userRows = await conn.fetch("SELECT * FROM users ORDER BY created_at DESC")
    users = []
    for row in userRows:
        userData = await buildUserWithGroups(conn, dict(row))
        users.append(UserWithPermissionsSchema(**userData))
    return users


# Playlists are shared by anyone who may see the music library.
PLAYLIST_SHARE_PERMISSION = "music.view"


def grantingPermissions(permission: str) -> List[str]:
    """Stored permission names that give the permission, itself included, through the hierarchy."""
    granting = {name for name in PERMISSION_HIERARCHY if permission in expandPermissions({name})}
    return sorted(granting | {permission})


@router.get("/directory")
async def userDirectory(
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(get_current_user),
):
    """
    Active accounts that may share playlists, for picking people by name. Any signed-in user
    may read it, so it holds the id, username and display name only. Accounts have no
    display name of their own, so it is the username.
    """
    rows = await conn.fetch(
        """
        SELECT u.id, u.username FROM users u
        WHERE u.is_active AND EXISTS (
            SELECT 1 FROM user_groups ug
            JOIN permission_group_permissions pgp ON pgp.group_id = ug.group_id
            WHERE ug.user_id = u.id AND pgp.permission_name = ANY($1::text[])
        )
        ORDER BY lower(u.username), u.id
        """,
        grantingPermissions(PLAYLIST_SHARE_PERMISSION),
    )
    return {"users": [{"id": row["id"], "username": row["username"], "displayName": row["username"]} for row in rows]}


@router.get("/invites")
async def listInvites(
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.users")),
):
    """Invite links not used yet and not expired, and the lifetimes a new invite can have."""
    return {
        "invites": await account_links.pendingInvites(conn),
        "hoursChoices": list(account_links.INVITE_HOURS_CHOICES),
        "defaultHours": account_links.DEFAULT_INVITE_HOURS,
    }


@router.post("/invites", status_code=status.HTTP_201_CREATED)
async def createInvite(
    invite: InviteCreate,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.users")),
):
    """
    Make an invite link. It creates one account even while registration is closed, and the
    account joins the chosen groups, or the self-registration group when none are chosen.
    The link is returned once.
    """
    if invite.hours not in account_links.INVITE_HOURS_CHOICES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported invite lifetime")
    if invite.groupIds:
        validGroupIds = await validateGroupIds(conn, invite.groupIds)
        if len(validGroupIds) != len(set(invite.groupIds)):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="One or more group IDs are invalid")
        await guardGroupAssignment(conn, currentUser, None, invite.groupIds)
    link = await account_links.createLink(
        conn,
        account_links.INVITE,
        currentUser.id,
        invite.hours,
        groupIds=invite.groupIds,
        note=(invite.note or "").strip() or None,
    )
    return {"id": link["id"], "path": link["path"], "expiresAt": link["expires_at"]}


@router.delete("/invites/{inviteId}", status_code=status.HTTP_204_NO_CONTENT)
async def revokeInvite(
    inviteId: int,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.users")),
):
    """Withdraw an invite that has not been used."""
    if not await account_links.revoke(conn, inviteId):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invite not found")


@router.get("/{userId}", response_model=UserWithPermissionsSchema)
async def getUser(
    userId: int,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.users")),
):
    """
    Get a specific user by ID with their groups and effective permissions.
    Requires system.users permission.
    """
    userRow = await conn.fetchrow("SELECT * FROM users WHERE id = $1", userId)

    if not userRow:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    userData = await buildUserWithGroups(conn, dict(userRow))
    return UserWithPermissionsSchema(**userData)


@router.post("/", response_model=UserWithPermissionsSchema, status_code=status.HTTP_201_CREATED)
async def createUser(
    userData: UserAdminCreate,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.users")),
):
    """
    Create a new user with group assignments.
    Requires system.users permission.
    """
    # Check if username exists
    existingUser = await conn.fetchrow(
        "SELECT id FROM users WHERE username = $1",
        userData.username,
    )

    if existingUser:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Username already exists")

    # Validate group IDs if provided
    if userData.groupIds:
        validGroupIds = await validateGroupIds(conn, userData.groupIds)
        if len(validGroupIds) != len(set(userData.groupIds)):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="One or more group IDs are invalid")
        await guardGroupAssignment(conn, currentUser, None, userData.groupIds)

    # Hash password and create user
    hashedPassword = get_password_hash(userData.password)

    userRow = await conn.fetchrow(
        """
        INSERT INTO users (username, hashed_password, is_active)
        VALUES ($1, $2, $3)
        RETURNING *
        """,
        userData.username,
        hashedPassword,
        userData.isActive,
    )

    userId = userRow["id"]
    await createDefaultProfile(conn, userId, userData.username)

    # Assign user to groups
    if userData.groupIds:
        await setUserGroups(conn, userId, userData.groupIds, currentUser.id)

    await bumpAuthVersion()

    # Build response with groups
    responseData = await buildUserWithGroups(conn, dict(userRow))
    return UserWithPermissionsSchema(**responseData)


@router.put("/{userId}", response_model=UserWithPermissionsSchema)
async def updateUser(
    userId: int,
    userData: UserAdminUpdate,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.users")),
):
    """
    Update a user including group assignments.
    Requires system.users permission.
    """
    # Check if user exists
    existingUser = await conn.fetchrow("SELECT * FROM users WHERE id = $1", userId)

    if not existingUser:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    # Prevent self-deactivation
    if userId == currentUser.id and userData.isActive is False:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot deactivate your own account")

    # Check if new username already exists
    if userData.username and userData.username != existingUser["username"]:
        usernameExists = await conn.fetchrow(
            "SELECT id FROM users WHERE username = $1 AND id != $2",
            userData.username,
            userId,
        )
        if usernameExists:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Username already exists")

    await guardAdminAccount(conn, currentUser, userId)

    # Validate group IDs if provided
    if userData.groupIds is not None:
        validGroupIds = await validateGroupIds(conn, userData.groupIds)
        if len(validGroupIds) != len(set(userData.groupIds)):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="One or more group IDs are invalid")
        await guardGroupAssignment(conn, currentUser, userId, validGroupIds)

    # Build update query dynamically
    updateFields = []
    updateValues = []
    paramCount = 1

    if userData.username is not None:
        updateFields.append(f"username = ${paramCount}")
        updateValues.append(userData.username)
        paramCount += 1

    if userData.password is not None:
        hashedPassword = get_password_hash(userData.password)
        updateFields.append(f"hashed_password = ${paramCount}")
        updateValues.append(hashedPassword)
        paramCount += 1

    if userData.isActive is not None:
        updateFields.append(f"is_active = ${paramCount}")
        updateValues.append(userData.isActive)
        paramCount += 1

    if updateFields:
        # Add updated_at
        updateFields.append("updated_at = NOW()")

        # Build the final query
        query = f"""
            UPDATE users
            SET {', '.join(updateFields)}
            WHERE id = ${paramCount}
            RETURNING *
        """

        updateValues.append(userId)
        userRow = await conn.fetchrow(query, *updateValues)
    else:
        userRow = existingUser

    # Update group assignments if provided
    if userData.groupIds is not None:
        await setUserGroups(conn, userId, userData.groupIds, currentUser.id)

    # A new password signs the user's devices out, as a password reset does. An administrator
    # changing their own password keeps the device making the request.
    if userData.password is not None:
        await revokeUserSessions(
            conn, userId, exceptSessionId=currentUser.sessionId if userId == currentUser.id else None
        )

    await bumpAuthVersion()

    # Build response with groups
    responseData = await buildUserWithGroups(conn, dict(userRow))
    return UserWithPermissionsSchema(**responseData)


@router.delete("/{userId}", status_code=status.HTTP_204_NO_CONTENT)
async def deleteUser(
    userId: int,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.users")),
):
    """
    Delete a user.
    Requires system.users permission.
    """
    # Check if user exists
    existingUser = await conn.fetchrow("SELECT * FROM users WHERE id = $1", userId)

    if not existingUser:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    # Prevent self-deletion
    if userId == currentUser.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot delete your own account")

    await guardAdminAccount(conn, currentUser, userId)

    if await isUserAdmin(conn, userId) and await countAdminUsers(conn, excludeUserId=userId) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot delete the last administrator account"
        )

    await conn.execute("DELETE FROM users WHERE id = $1", userId)
    # The screenshot rows go with the user through the foreign key. Their image files are removed here.
    await asyncio.to_thread(screenshots.removeAccountImages, userId)

    await bumpAuthVersion()

    return None


@router.put("/{userId}/groups", response_model=UserWithPermissionsSchema)
async def setUserGroupsEndpoint(
    userId: int,
    groupData: UserGroupsUpdate,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.users")),
):
    """
    Set a user's group assignments.
    Requires system.users permission.
    """
    # Check if user exists
    userRow = await conn.fetchrow("SELECT * FROM users WHERE id = $1", userId)

    if not userRow:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    await guardAdminAccount(conn, currentUser, userId)

    # Validate group IDs
    validGroupIds = await validateGroupIds(conn, groupData.groupIds)
    if len(validGroupIds) != len(set(groupData.groupIds)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="One or more group IDs are invalid")
    await guardGroupAssignment(conn, currentUser, userId, validGroupIds)

    # Set user groups
    await setUserGroups(conn, userId, validGroupIds, currentUser.id)

    await bumpAuthVersion()

    # Build response with groups
    responseData = await buildUserWithGroups(conn, dict(userRow))
    return UserWithPermissionsSchema(**responseData)


@router.get("/{userId}/permissions", response_model=UserPermissionsResponse)
async def getUserPermissionsEndpoint(
    userId: int,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.users")),
):
    """
    Get effective permissions for a user.
    Requires system.users permission.
    """
    # Check if user exists
    userRow = await conn.fetchrow("SELECT * FROM users WHERE id = $1", userId)

    if not userRow:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    permissions = await getUserPermissions(conn, userId)

    return UserPermissionsResponse(userId=userId, permissions=list(permissions))


@router.put("/{userId}/password", response_model=UserWithPermissionsSchema)
async def resetUserPassword(
    userId: int,
    passwordData: UserPasswordReset,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("users.password.reset")),
):
    """
    Reset a user's password.
    Requires users.password.reset permission.
    """
    # Check if user exists
    existingUser = await conn.fetchrow("SELECT * FROM users WHERE id = $1", userId)

    if not existingUser:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    await guardAdminAccount(conn, currentUser, userId)

    # Hash new password
    hashedPassword = get_password_hash(passwordData.password)

    userRow = await conn.fetchrow(
        """
        UPDATE users
        SET hashed_password = $1, updated_at = NOW()
        WHERE id = $2
        RETURNING *
        """,
        hashedPassword,
        userId,
    )

    # The old password signed those devices in, so they sign in again with the new one. An
    # administrator resetting their own password keeps the device making the request.
    await revokeUserSessions(conn, userId, exceptSessionId=currentUser.sessionId if userId == currentUser.id else None)
    await bumpAuthVersion()

    # Build response with groups
    responseData = await buildUserWithGroups(conn, dict(userRow))
    return UserWithPermissionsSchema(**responseData)


@router.post("/{userId}/reset-link", status_code=status.HTTP_201_CREATED)
async def createResetLink(
    userId: int,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("users.password.reset")),
):
    """
    Make a link that lets the user choose a new password themselves. It replaces any
    earlier reset link for the user, works once, and is returned once.
    """
    if not await conn.fetchval("SELECT id FROM users WHERE id = $1", userId):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    await guardAdminAccount(conn, currentUser, userId)
    link = await account_links.createLink(
        conn, account_links.RESET, currentUser.id, account_links.RESET_HOURS, userId=userId
    )
    return {"path": link["path"], "expiresAt": link["expires_at"]}


@router.put("/{userId}/toggle-active", response_model=UserWithPermissionsSchema)
async def toggleUserActive(
    userId: int,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.users")),
):
    """
    Toggle user active status.
    Requires system.users permission.
    """
    # Check if user exists
    existingUser = await conn.fetchrow("SELECT * FROM users WHERE id = $1", userId)

    if not existingUser:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    # Prevent self-deactivation
    if userId == currentUser.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot toggle your own account status")

    await guardAdminAccount(conn, currentUser, userId)

    newStatus = not existingUser["is_active"]

    userRow = await conn.fetchrow(
        """
        UPDATE users
        SET is_active = $1, updated_at = NOW()
        WHERE id = $2
        RETURNING *
        """,
        newStatus,
        userId,
    )

    await bumpAuthVersion()

    # Build response with groups
    responseData = await buildUserWithGroups(conn, dict(userRow))
    return UserWithPermissionsSchema(**responseData)


async def requireUserExists(conn: asyncpg.Connection, userId: int) -> None:
    if not await conn.fetchval("SELECT 1 FROM users WHERE id = $1", userId):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")


@router.get("/{userId}/sessions", response_model=List[UserSessionInfo])
async def listUserSessions(
    userId: int,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.users")),
):
    """
    The devices signed in to a user's account, most recently active first.
    Requires system.users permission.
    """
    await requireUserExists(conn, userId)
    return [
        UserSessionInfo(**session, current=session["id"] == currentUser.sessionId)
        for session in await listSessions(conn, userId)
    ]


@router.delete("/{userId}/sessions/{sessionId}", status_code=status.HTTP_204_NO_CONTENT)
async def revokeUserSession(
    userId: int,
    sessionId: str,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.users")),
):
    """
    Sign out one device of a user. Its tokens stop working at once.
    Requires system.users permission.
    """
    await requireUserExists(conn, userId)
    await guardAdminAccount(conn, currentUser, userId)
    parsedId = parseSessionId(sessionId)
    owner = await loadSessionOwner(conn, parsedId) if parsedId else None
    if owner is None or owner["userId"] != userId:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    await revokeSessions(conn, [parsedId])


@router.post("/{userId}/sessions/revoke-all", response_model=SessionRevokeResult)
async def revokeAllUserSessions(
    userId: int,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission("system.users")),
):
    """
    Sign out every device of a user. When the user is the caller, the device making this
    request stays signed in.
    Requires system.users permission.
    """
    await requireUserExists(conn, userId)
    await guardAdminAccount(conn, currentUser, userId)
    keep = currentUser.sessionId if userId == currentUser.id else None
    revoked = await revokeUserSessions(conn, userId, exceptSessionId=keep)
    return SessionRevokeResult(revoked=len(revoked))
