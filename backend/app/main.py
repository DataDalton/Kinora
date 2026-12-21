import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.db import ApiPool, PoolTimeout, init_pool, close_pool
from app.core.http_client import close_http_client
from app.api.v1.router import api_router
from app.core.integer_range import installIntegerRangeHandlers


class ForwardedProtoMiddleware:
    """
    Rewrites the request scheme from the X-Forwarded-Proto header set by the Caddy
    reverse proxy. Caddy terminates TLS and forwards plain HTTP to the backend, so
    without this the backend builds trailing-slash redirects and URLs as http://,
    which browsers block as a cross-origin (https to http) request. This restores the
    original https scheme so redirects stay same-origin and WebSocket URLs use wss.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = dict(scope.get("headers") or [])
            forwarded_proto = headers.get(b"x-forwarded-proto")
            if forwarded_proto:
                proto = forwarded_proto.decode("latin-1").split(",")[0].strip()
                if scope["type"] == "websocket":
                    scope["scheme"] = "wss" if proto == "https" else "ws"
                else:
                    scope["scheme"] = proto
        await self.app(scope, receive, send)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler for startup and shutdown events."""
    # Initialize database connection pool (connects to PgBouncer)
    await init_pool(ApiPool)
    # The system groups take their names, colors and descriptions from app.core.permissions.
    from app.core.permissions import syncSystemGroups
    from app.db import get_pool

    async with (await get_pool()).acquire() as conn:
        await syncSystemGroups(conn)
        # Creates the server id on first boot and hands the identity to the LAN announcer.
        from app.services.server_identity import publishIdentity

        try:
            await publishIdentity(conn)
        except Exception as e:
            print(f"The server identity for the LAN announcer was not written. {e}")
    # Register the bundled qBittorrent and create the root folders on first boot (Docker
    # only, never overriding a manually configured client or existing folders).
    from app.api.v1.endpoints.setup import (
        ensure_bundled_download_client,
        ensure_bundled_root_folders,
        bind_qbittorrent_when_tunnel_ready,
        harden_qbittorrent_when_ready,
    )

    await ensure_bundled_download_client()
    await ensure_bundled_root_folders()
    # Runs alongside the application rather than before it, because the VPN tunnel can
    # take longer to come up than the rest of the stack and the binding needs it.
    bindingTask = asyncio.create_task(bind_qbittorrent_when_tunnel_ready())
    # Same reason for the WebUI hardening, which waits for qBittorrent to answer.
    hardeningTask = asyncio.create_task(harden_qbittorrent_when_ready())
    # Links the Jellyfin bundled by docker-compose.jellyfin.yml once it answers.
    from app.services.jellyfin_setup import startLinking

    jellyfinTask = startLinking()
    # Puts the fingerprint of Caddy's root certificate into the LAN announcement once Caddy serves it.
    from app.services.server_identity import publishRootFingerprint

    rootFingerprintTask = asyncio.create_task(publishRootFingerprint())
    # Writes Caddy's configuration from Settings > Network and keeps the domain's DNS record current.
    from app.services.caddy_site import keepCaddySite

    caddySiteTask = asyncio.create_task(keepCaddySite())
    # Forwards realtime messages published by Celery workers and other API processes to the
    # WebSockets this process holds.
    from app.core.webtransport import webtransport_manager

    realtimeTask = asyncio.create_task(webtransport_manager.listen())
    # Reclaim FlareSolverr browsers held by sessions whose owning process has exited.
    try:
        from app.services.cloudflare.flaresolverr import flaresolverr

        await flaresolverr.reap_orphan_sessions()
    except Exception as e:
        print(f"FlareSolverr session cleanup skipped: {e}")
    yield
    # Shutdown: stop the pending binding retry, then close the pool and HTTP client
    bindingTask.cancel()
    rootFingerprintTask.cancel()
    caddySiteTask.cancel()
    hardeningTask.cancel()
    realtimeTask.cancel()
    if jellyfinTask:
        jellyfinTask.cancel()
    await close_pool()
    await close_http_client()


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="Unified media management platform - The fastest, most efficient alternative to Sonarr/Radarr/Prowlarr",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)

# GZip compression for responses over 1KB
app.add_middleware(GZipMiddleware, minimum_size=1000)

# CORS configuration
cors_origins = settings.get_cors_origins() or ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Trust the proxy's X-Forwarded-Proto. Added last so it wraps the other middleware and
# fixes the scheme before routing builds any redirect or URL.
app.add_middleware(ForwardedProtoMiddleware)

# Include API router
app.include_router(api_router, prefix="/api/v1")

# Oversized integer ids answer 404 or 422 instead of failing in asyncpg with a 500.
installIntegerRangeHandlers(app)


@app.exception_handler(PoolTimeout)
async def databaseBusy(request: Request, error: PoolTimeout):
    """Every database connection stayed in use for the whole wait."""
    return JSONResponse(
        status_code=503,
        content={"detail": "The server is busy. Try again in a moment."},
        headers={"Retry-After": "5"},
    )


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return JSONResponse(
        content={
            "status": "healthy",
            "app": settings.APP_NAME,
            "version": settings.APP_VERSION,
            "environment": settings.ENVIRONMENT,
        }
    )


@app.get("/")
async def root():
    """Root endpoint."""
    return JSONResponse(
        content={
            "message": f"Welcome to {settings.APP_NAME}",
            "version": settings.APP_VERSION,
            "docs": "/api/docs",
        }
    )
