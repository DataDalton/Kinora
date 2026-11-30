from fastapi import APIRouter

from app.api.v1.endpoints import (
    auth,
    users,
    movies,
    shows,
    anime,
    music,
    search,
    discover,
    webtransport,
    settings,
    media_profiles,
    transcoding,
    library_import,
    setup,
    two_factor,
    tags,
    history,
    blocklist,
    bulk,
    files,
    root_folders,
    permissions,
    requests,
    library_search,
    system_status,
    downloads,
    notifications,
    admin_data,
    trusted_uploaders,
    push,
    calendar,
    indexers,
    mesh,
    proactive,
    media_types,
)

api_router = APIRouter()

# Include all endpoint routers
api_router.include_router(auth.router, prefix="/auth", tags=["authentication"])
api_router.include_router(two_factor.router, prefix="/2fa", tags=["two-factor-auth"])
api_router.include_router(users.router, prefix="/users", tags=["users"])
api_router.include_router(setup.router, prefix="/setup", tags=["setup"])
api_router.include_router(movies.router, prefix="/movies", tags=["movies"])
api_router.include_router(shows.router, prefix="/shows", tags=["shows"])
api_router.include_router(anime.router, prefix="/anime", tags=["anime"])
api_router.include_router(music.router, prefix="/music", tags=["music"])
api_router.include_router(search.router, prefix="/search", tags=["search"])
api_router.include_router(trusted_uploaders.router, prefix="/trusted-uploaders", tags=["trusted-uploaders"])
api_router.include_router(discover.router, prefix="/discover", tags=["discover"])
api_router.include_router(webtransport.router, prefix="/ws", tags=["real-time"])
api_router.include_router(settings.router, prefix="/settings", tags=["settings"])
api_router.include_router(media_profiles.router, prefix="/media-profiles", tags=["media-profiles"])
api_router.include_router(transcoding.router, prefix="/transcoding", tags=["transcoding"])
api_router.include_router(library_import.router, prefix="/library-import", tags=["library-import"])
api_router.include_router(tags.router, prefix="/tags", tags=["tags"])
api_router.include_router(history.router, prefix="/history", tags=["history"])
api_router.include_router(blocklist.router, prefix="/blocklist", tags=["blocklist"])
api_router.include_router(bulk.router, prefix="/bulk", tags=["bulk-operations"])
api_router.include_router(files.router, prefix="/files", tags=["file-management"])
api_router.include_router(root_folders.router, prefix="/root-folders", tags=["root-folders"])
api_router.include_router(permissions.router, prefix="/permissions", tags=["permissions"])
api_router.include_router(requests.router, prefix="/requests", tags=["requests"])
api_router.include_router(library_search.router, prefix="/library-search", tags=["library-search"])
api_router.include_router(system_status.router, prefix="/system/status", tags=["system-status"])
api_router.include_router(downloads.router, prefix="/downloads", tags=["downloads"])
api_router.include_router(notifications.router, prefix="/notifications", tags=["notifications"])
api_router.include_router(admin_data.router, prefix="/admin", tags=["admin-data"])
api_router.include_router(push.router, prefix="/push", tags=["push"])
api_router.include_router(calendar.router, prefix="/calendar", tags=["calendar"])
api_router.include_router(indexers.router, prefix="/indexers", tags=["indexers"])
api_router.include_router(mesh.router, prefix="/mesh", tags=["mesh"])
api_router.include_router(proactive.router, prefix="/proactive-indexing", tags=["proactive-indexing"])
api_router.include_router(media_types.router, prefix="/media-types", tags=["media-types"])
