"""
Setup endpoints for initial application configuration.
First-time setup wizard for configuring download clients, API keys, and root folders.
"""

import asyncio
from fastapi import APIRouter, Depends, HTTPException, status
from typing import Optional, List
from pydantic import BaseModel, Field
import asyncpg
import os
from pathlib import Path

from app.db import get_db, get_statement_db
from app.api.v1.endpoints.auth import get_current_user, require_permission
from app.schemas.user import UserWithPermissions
from app.services.download_clients.qbittorrent import QBittorrentClient
from app.core.config import settings
from app.core.security import decrypt_value, encrypt_value
from app.services.folder_selector import folderSelector
from app.services import media_types
from app.services.app_settings import INTERNAL_CATEGORY

router = APIRouter()


def _defaultMinutes(setting: str) -> str:
    """The default interval of the scheduled job a setting controls, as the stored text."""
    from app.tasks.jobs import JOBS

    return str(next(job.defaultMinutes for job in JOBS if job.setting == setting))


async def ensure_bundled_root_folders() -> None:
    """
    Create the library and download root folders on first boot, so the setup wizard needs
    no folder step. Runs only when AUTO_ROOT_FOLDERS is on and no root folders exist yet.
    All four media roots live under MEDIA_ROOT and share the DOWNLOADS_ROOT download
    folder, which is on the same filesystem so completed downloads hardlink in.
    """
    if not settings.AUTO_ROOT_FOLDERS:
        return
    try:
        from app.db import get_pool

        media_root = settings.MEDIA_ROOT
        download_root = settings.DOWNLOADS_ROOT
        folders = list(media_types.SCOPE_LABELS.items())

        pool = await get_pool()
        async with pool.acquire() as conn:
            # Serialize across worker processes so the check-then-create cannot race.
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock(4915624)")
                existing = await conn.fetchval("SELECT COUNT(*) FROM root_folders")
                if existing:
                    return
                for media_type, name in folders:
                    await folderSelector.createFolder(
                        conn,
                        mediaType=media_type,
                        name=name,
                        rootPath=os.path.join(media_root, media_type),
                        downloadPath=download_root,
                    )
                print(f"[INIT] Auto-created root folders under {media_root}")
    except Exception as e:
        print(f"[INIT] Root folder auto-config skipped: {e}")


async def ensure_bundled_download_client() -> None:
    """
    Register the bundled qBittorrent as the download client on first boot, so the setup
    wizard is not required for the default Docker deployment. Runs only when
    QBITTORRENT_AUTOCONFIG is on and no download client exists yet, so a manually
    configured client is never replaced. The client is registered with the seeded login,
    and ensure_qbittorrent_hardened then replaces the seeded password with the generated one.
    Its automation settings start empty, so they read as the AutomationSettings defaults,
    which point the VPN safety checks at the bundled gluetun control server.
    """
    if not settings.QBITTORRENT_AUTOCONFIG:
        return
    try:
        from app.db import get_pool

        pool = await get_pool()
        async with pool.acquire() as conn:
            # Serialize across the worker processes that all run this on startup, so the
            # check-then-insert cannot race into duplicate rows.
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock(4915623)")
                if await conn.fetchval("SELECT EXISTS (SELECT 1 FROM download_clients)"):
                    return
                await conn.execute(
                    """
                    INSERT INTO download_clients (
                        name, client_type, host, port, username, encrypted_password,
                        use_ssl, is_enabled, is_default, test_status
                    )
                    VALUES ($1, 'qbittorrent', $2, $3, $4, $5, FALSE, TRUE, TRUE, 'untested')
                    """,
                    "qBittorrent (bundled)",
                    settings.QBITTORRENT_HOST,
                    settings.QBITTORRENT_PORT,
                    settings.QBITTORRENT_USERNAME,
                    encrypt_value(settings.QBITTORRENT_PASSWORD),
                )
                print(
                    f"[INIT] Registered bundled qBittorrent at "
                    f"{settings.QBITTORRENT_HOST}:{settings.QBITTORRENT_PORT}"
                )
    except Exception as e:
        print(f"[INIT] Bundled qBittorrent auto-config skipped: {e}")


# The tunnel takes time to come up after gluetun starts, and the interface does not
# exist until it does, so the binding is retried rather than attempted once.
BINDING_RETRY_SECONDS = 15
BINDING_RETRY_LIMIT = 40


async def ensure_qbittorrent_interface_binding() -> bool:
    """
    Bind the bundled qBittorrent to the VPN tunnel interface as a kill switch on top of
    gluetun's firewall. Runs only when QBITTORRENT_AUTOCONFIG is on and qBittorrent is not
    already bound. The VPN interface is auto-detected from qBittorrent's own interface list
    (tun* or wg*), so it works whether gluetun names it tun0 or wg0, and it binds only to an
    interface that actually exists. A manual binding is never overridden.

    Returns True once the question is settled, meaning bound now, bound already, or
    autoconfig turned off. Returns False while the answer depends on something that is
    not ready yet, which tells the caller to try again.
    """
    if not settings.QBITTORRENT_AUTOCONFIG:
        return True
    try:
        from app.services.download_clients.qbittorrent import get_qbittorrent_client

        client = await get_qbittorrent_client()
        if not client:
            return False

        prefs = await client.get_preferences()
        if prefs.get("current_network_interface"):
            return True  # Already bound, respect the existing choice.

        interfaces = await client.get_network_interfaces()
        vpn_interface = None
        for iface in interfaces:
            value = iface.get("value") or iface.get("name") or ""
            if value.startswith("tun") or value.startswith("wg"):
                vpn_interface = value
                break

        if not vpn_interface:
            return False

        await client.set_preferences({"current_network_interface": vpn_interface})
        print(f"[INIT] Bound qBittorrent to VPN interface {vpn_interface}")
        return True
    except Exception as e:
        print(f"[INIT] qBittorrent interface binding not ready yet: {e}")
        return False


async def bind_qbittorrent_when_tunnel_ready() -> None:
    """
    Keep attempting the interface binding until it succeeds or the window closes.

    Meant to run in the background rather than during startup, so a tunnel that is slow
    to come up delays the kill switch instead of the whole application. Attempting this
    once at boot left qBittorrent unbound whenever the backend won the race with gluetun,
    and nothing retried until the next restart.
    """
    for _ in range(BINDING_RETRY_LIMIT):
        if await ensure_qbittorrent_interface_binding():
            return
        await asyncio.sleep(BINDING_RETRY_SECONDS)

    print("[INIT] qBittorrent never reported a VPN interface, leaving it unbound")


# WebUI settings the bundled qBittorrent runs with once hardened. Every client must log
# in (no subnet or localhost bypass), cross-site requests are refused, and only the host
# names the WebUI is really reached by are accepted.
QBITTORRENT_HARDENED_PREFERENCES = {
    "bypass_auth_subnet_whitelist_enabled": False,
    "bypass_local_auth": False,
    "web_ui_csrf_protection_enabled": True,
    "web_ui_host_header_validation_enabled": True,
    "web_ui_domain_list": "localhost;127.0.0.1;[::1];gluetun",
}


async def ensure_qbittorrent_hardened() -> bool:
    """
    Harden the bundled qBittorrent WebUI. Applies QBITTORRENT_HARDENED_PREFERENCES and,
    while the stored password is still the seeded default, replaces it with the random
    password the bootstrap wrote to the secrets volume (qbittorrent_password). A password
    the user chose is never replaced, and a client the user configured elsewhere is left
    alone. qBittorrent applies the new password first and the stored copy is updated
    after, so the two never disagree for longer than one request.

    Returns True once settled, False while qBittorrent is not reachable yet.
    """
    if not settings.QBITTORRENT_AUTOCONFIG:
        return True
    try:
        from app.db import get_pool
        from app.services.download_clients.qbittorrent import get_qbittorrent_client

        client = await get_qbittorrent_client()
        if not client:
            return False
        if client.host != settings.QBITTORRENT_HOST or client.port != settings.QBITTORRENT_PORT:
            return True

        secret = settings._read_secret_file("qbittorrent_password")
        pool = await get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                # One API process applies the change while the others wait and then see it done.
                await conn.execute("SELECT pg_advisory_xact_lock(4915624)")
                row = await conn.fetchrow(
                    "SELECT id, encrypted_password FROM download_clients "
                    "WHERE client_type = 'qbittorrent' AND host = $1 AND port = $2 ORDER BY is_default DESC, id LIMIT 1",
                    settings.QBITTORRENT_HOST,
                    settings.QBITTORRENT_PORT,
                )
                if not row:
                    return True
                storedPassword = decrypt_value(row["encrypted_password"])
                client.password = storedPassword

                prefs = await client.get_preferences()
                changes = {k: v for k, v in QBITTORRENT_HARDENED_PREFERENCES.items() if prefs.get(k) != v}
                rotate = bool(secret) and storedPassword == settings.QBITTORRENT_PASSWORD and secret != storedPassword
                if rotate:
                    changes["web_ui_password"] = secret
                if not changes:
                    return True

                await client.set_preferences(changes)
                if rotate:
                    # Every client entry for the bundled qBittorrent takes the new password, so
                    # none of them is left signing in with the one it replaced.
                    await conn.execute(
                        "UPDATE download_clients SET encrypted_password = $1, updated_at = NOW() "
                        "WHERE client_type = 'qbittorrent' AND host = $2 AND port = $3",
                        encrypt_value(secret),
                        settings.QBITTORRENT_HOST,
                        settings.QBITTORRENT_PORT,
                    )
                    client.password = secret
        applied = sorted(k for k in changes if k != "web_ui_password")
        print(f"[INIT] Hardened qBittorrent WebUI ({', '.join(applied) or 'no setting changes'})")
        if rotate:
            print("[INIT] Replaced the seeded qBittorrent password with the generated one from the secrets volume")
        return True
    except Exception as e:
        print(f"[INIT] qBittorrent hardening not ready yet: {e}")
        return False


async def harden_qbittorrent_when_ready() -> None:
    """Keep attempting the WebUI hardening until qBittorrent answers or the window closes."""
    for _ in range(BINDING_RETRY_LIMIT):
        if await ensure_qbittorrent_hardened():
            return
        await asyncio.sleep(BINDING_RETRY_SECONDS)
    print("[INIT] qBittorrent never answered, WebUI hardening skipped until the next start")


class SetupStatusResponse(BaseModel):
    """Response for setup status check"""

    is_setup_complete: bool
    has_download_client: bool
    has_tmdb_key: bool
    has_root_folders: bool
    is_admin: bool
    # Setup was finished once, which also added the default settings and media profile.
    is_finished: bool


class QBittorrentSetupRequest(BaseModel):
    """Request to configure qBittorrent"""

    name: str = Field(..., description="Display name for this client")
    host: str = Field(..., description="IP or hostname")
    port: int = Field(..., ge=1, le=65535, description="Port number")
    username: str = Field(..., description="qBittorrent username")
    password: str = Field(..., description="qBittorrent password")
    use_ssl: bool = Field(default=False, description="Use HTTPS")


class TMDBSetupRequest(BaseModel):
    """Request to configure TMDB API key"""

    api_key: str = Field(..., min_length=32, description="TMDB API v3 key")


@router.get("/qbittorrent-webui-login")
async def get_qbittorrent_webui_login(current_user=Depends(require_permission("system.admin"))):
    """
    The login for the bundled qBittorrent WebUI, for administrators. After hardening the
    WebUI needs a password from every client, and the generated one lives only in the
    secrets volume and the stored download client.
    """
    from app.db import get_pool

    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT username, encrypted_password FROM download_clients "
            "WHERE client_type = 'qbittorrent' AND host = $1 AND port = $2 LIMIT 1",
            settings.QBITTORRENT_HOST,
            settings.QBITTORRENT_PORT,
        )
    if not row:
        raise HTTPException(status_code=404, detail="No bundled qBittorrent is configured")
    return {
        "url": "http://127.0.0.1:8080",
        "username": row["username"],
        "password": decrypt_value(row["encrypted_password"]),
    }


@router.get("/status", response_model=SetupStatusResponse)
async def get_setup_status(
    current_user: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Check if setup is complete and what steps are remaining.
    """
    # Check for download client
    has_download_client = await conn.fetchval("SELECT EXISTS(SELECT 1 FROM download_clients WHERE is_enabled = TRUE)")

    # The TMDB key is set in app_settings or in the environment, the same two places the TMDB client reads.
    from app.services.metadata.tmdb import tmdbApiKey

    has_tmdb_key = bool(await tmdbApiKey(conn))

    # Check for root folders - requires at least one active folder per media type
    mediaTypes = media_types.SCOPES
    hasAllFolders = True
    for mediaType in mediaTypes:
        folderCount = await conn.fetchval(
            "SELECT COUNT(*) FROM root_folders WHERE media_type = $1 AND is_active = TRUE", mediaType
        )
        if not folderCount or folderCount == 0:
            hasAllFolders = False
            break
    has_root_folders = hasAllFolders

    is_setup_complete = has_download_client and has_tmdb_key and has_root_folders

    # Check if user has system.admin permission
    is_admin = "system.admin" in current_user.permissions

    return SetupStatusResponse(
        is_setup_complete=is_setup_complete,
        has_download_client=has_download_client,
        has_tmdb_key=has_tmdb_key,
        has_root_folders=has_root_folders,
        is_admin=is_admin,
        is_finished=await conn.fetchval("SELECT value FROM app_settings WHERE key = 'setup_complete'") == "true",
    )


@router.post("/qbittorrent")
async def setup_qbittorrent(
    config: QBittorrentSetupRequest,
    current_user: UserWithPermissions = Depends(require_permission("system.admin")),
    db: asyncpg.Pool = Depends(get_statement_db),
):
    """
    Configure qBittorrent download client.
    Only administrators can configure setup. No connection is held while qBittorrent answers.
    """

    # Test connection first
    try:
        client = QBittorrentClient(
            host=config.host,
            port=config.port,
            username=config.username,
            password=config.password,
            use_ssl=config.use_ssl,
        )

        # Test connection
        is_connected = await client.test_connection()

        if not is_connected:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to connect to qBittorrent. Check host, port, and credentials.",
            )

        # Add default categories for media types (ignore if they already exist)
        try:
            await client.add_category("movies", "/downloads/movies")
        except Exception:
            pass
        try:
            await client.add_category("shows", "/downloads/shows")
        except Exception:
            pass
        try:
            await client.add_category("anime", "/downloads/anime")
        except Exception:
            pass
        try:
            await client.add_category("music", "/downloads/music")
        except Exception:
            pass

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"qBittorrent connection test failed: {str(e)}"
        )

    # Encrypt password
    encrypted_password = encrypt_value(config.password)

    async with db.acquire() as conn:
        await saveQbittorrentClient(conn, config, encrypted_password)
    return {"status": "success", "message": "qBittorrent configured successfully"}


async def saveQbittorrentClient(
    conn: asyncpg.Connection, config: QBittorrentSetupRequest, encryptedPassword: str
) -> int:
    """
    Store the qBittorrent login from setup as the default download client. A client already
    registered for the same host and port, such as the bundled one, takes the new login and
    keeps its name, so one qBittorrent never shows as two clients with different passwords.
    Returns the client's id.
    """
    async with conn.transaction():
        existingId = await conn.fetchval(
            "SELECT id FROM download_clients WHERE client_type = 'qbittorrent' AND host = $1 AND port = $2 "
            "ORDER BY is_default DESC, id LIMIT 1",
            config.host,
            config.port,
        )
        await conn.execute(
            "UPDATE download_clients SET is_default = FALSE WHERE is_default = TRUE AND id IS DISTINCT FROM $1",
            existingId,
        )
        if existingId is not None:
            await conn.execute(
                """
                UPDATE download_clients
                SET username = $2, encrypted_password = $3, use_ssl = $4, is_enabled = TRUE, is_default = TRUE,
                    test_status = 'success', last_tested = NOW(), updated_at = NOW()
                WHERE id = $1
                """,
                existingId,
                config.username,
                encryptedPassword,
                config.use_ssl,
            )
            return existingId
        return await conn.fetchval(
            """
            INSERT INTO download_clients (
                name, client_type, host, port, username, encrypted_password,
                use_ssl, is_enabled, is_default, test_status, last_tested
            )
            VALUES ($1, 'qbittorrent', $2, $3, $4, $5, $6, TRUE, TRUE, 'success', NOW())
            RETURNING id
            """,
            config.name,
            config.host,
            config.port,
            config.username,
            encryptedPassword,
            config.use_ssl,
        )


@router.post("/tmdb")
async def setup_tmdb(
    config: TMDBSetupRequest,
    current_user: UserWithPermissions = Depends(require_permission("system.admin")),
    db: asyncpg.Pool = Depends(get_statement_db),
):
    """
    Configure TMDB API key.
    Only administrators can configure setup.
    """

    # Test the API key
    from app.core.http_client import http_get

    try:
        response = await http_get(f"https://api.themoviedb.org/3/configuration?api_key={config.api_key}")
        if response.status_code != 200:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid TMDB API key")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"Failed to validate TMDB API key: {str(e)}"
        )

    from app.services.metadata.tmdb import TMDB_API_KEY_SETTING

    # Save encrypted API key
    encrypted_key = encrypt_value(config.api_key)

    # Upsert setting
    await db.execute(
        """
        INSERT INTO app_settings (key, value, value_type, is_encrypted, category, description)
        VALUES ($1, $2, $3, $4, $5, $6)
        ON CONFLICT (key) DO UPDATE SET value = $2, updated_at = NOW()
        """,
        TMDB_API_KEY_SETTING,
        encrypted_key,
        "string",
        True,
        "api_keys",
        "TMDB API v3 Key for fetching movie and TV show metadata",
    )

    return {"status": "success", "message": "TMDB API key configured successfully"}


@router.post("/complete")
async def mark_setup_complete(
    current_user: UserWithPermissions = Depends(require_permission("system.admin")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Mark setup as complete after all steps are done.
    Only administrators can complete setup.
    """

    # Verify all required setup is complete
    status_response = await get_setup_status(current_user, conn)

    if not status_response.is_setup_complete:
        missing = []
        if not status_response.has_download_client:
            missing.append("download client")
        if not status_response.has_tmdb_key:
            missing.append("TMDB API key")
        if not status_response.has_root_folders:
            missing.append("root folders")

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"Setup incomplete. Missing: {', '.join(missing)}"
        )

    # Mark setup as complete and initialize system settings
    settings_to_create = [
        (
            "setup_complete",
            "true",
            "boolean",
            False,
            INTERNAL_CATEGORY,
            "Indicates if initial setup wizard has been completed",
        ),
        ("allow_user_registration", "false", "boolean", False, "system", "Allow new users to register accounts"),
        (
            "rss_sync_interval",
            _defaultMinutes("rss_sync_interval"),
            "integer",
            False,
            "system",
            "RSS feed sync interval in minutes",
        ),
        (
            "auto_search_interval",
            _defaultMinutes("auto_search_interval"),
            "integer",
            False,
            "system",
            "Automatic search interval in minutes for monitored content",
        ),
        (
            "upgrade_search_interval",
            _defaultMinutes("upgrade_search_interval"),
            "integer",
            False,
            "system",
            "Upgrade search interval in minutes for quality upgrades",
        ),
    ]

    # setup_complete is always set. The other rows are defaults, added only when missing, so
    # completing setup again never resets a setting an admin has changed.
    for key, value, value_type, is_encrypted, category, description in settings_to_create:
        conflict = "DO UPDATE SET value = $2, updated_at = NOW()" if key == "setup_complete" else "DO NOTHING"
        await conn.execute(
            f"""
            INSERT INTO app_settings (key, value, value_type, is_encrypted, category, description)
            VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (key) {conflict}
            """,
            key,
            value,
            value_type,
            is_encrypted,
            category,
            description,
        )

    # A fresh install gets one profile, so items can be added and searched right away. It
    # uses the same defaults as a new profile in the editor, on the Trusted template.
    profileCreated = False
    if not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM media_profiles)"):
        from app.api.v1.endpoints.media_profiles import MediaProfileCreate, insertMediaProfile

        await insertMediaProfile(conn, MediaProfileCreate(name="Default", languages=["en"]))
        profileCreated = True

    return {"status": "success", "message": "Setup completed successfully", "profile_created": profileCreated}


class DirectoryItem(BaseModel):
    """Response for directory browser item"""

    name: str
    path: str
    is_directory: bool


class BrowseDirectoryResponse(BaseModel):
    """Response for directory browsing"""

    current_path: str
    parent_path: Optional[str]
    items: List[DirectoryItem]


@router.get("/browse-directory", response_model=BrowseDirectoryResponse)
async def browse_directory(
    path: str = "/",
    current_user: UserWithPermissions = Depends(require_permission("system.admin")),
):
    """
    Browse filesystem directories for folder selection.
    Only administrators can browse directories.
    """

    try:
        # Handle Windows drive root listing
        import platform

        if platform.system() == "Windows" and (path == "/" or path == ""):
            # List available drives on Windows
            import string
            from pathlib import Path as PathLib

            drives = []
            for letter in string.ascii_uppercase:
                drive_path = f"{letter}:\\"
                if PathLib(drive_path).exists():
                    drives.append(DirectoryItem(name=f"{letter}:", path=drive_path, is_directory=True))
            return BrowseDirectoryResponse(current_path="Computer", parent_path=None, items=drives)

        # Normalize and validate path
        target_path = Path(path).resolve()

        # Check if path exists and is a directory
        if not target_path.exists():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Path does not exist: {path}")

        if not target_path.is_dir():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Path is not a directory: {path}")

        # Get parent path
        # On Windows, if we're at drive root (e.g., C:\), go back to drive list
        if platform.system() == "Windows" and target_path.parent == target_path:
            parent_path = "/"  # Signal to go back to drive listing
        else:
            parent_path = str(target_path.parent) if target_path.parent != target_path else None

        # List directory contents (directories only)
        items = []
        try:
            for entry in sorted(target_path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
                # Skip hidden files/folders on Unix
                if entry.name.startswith("."):
                    continue

                try:
                    is_dir = entry.is_dir()
                    items.append(DirectoryItem(name=entry.name, path=str(entry), is_directory=is_dir))
                except PermissionError, OSError:
                    # Skip files/folders we can't access
                    continue

        except PermissionError:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Permission denied accessing: {path}")

        return BrowseDirectoryResponse(current_path=str(target_path), parent_path=parent_path, items=items)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error browsing directory: {str(e)}"
        )
