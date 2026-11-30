"""Every per media type value lives in app.services.media_types and every other module reads it from there."""

import ast
import asyncio
import importlib
import pathlib

import pytest

from app.services import media_types

APP_ROOT = pathlib.Path(__file__).resolve().parents[2] / "app"

# Module attributes that held a copy of a media type map before media_types owned them.
REMOVED_COPIES = [
    ("app.api.v1.endpoints.bulk", "TABLE_MAP"),
    ("app.api.v1.endpoints.bulk", "VALID_MEDIA_TYPES"),
    ("app.api.v1.endpoints.files", "TABLE_MAP"),
    ("app.api.v1.endpoints.files", "VALID_MEDIA_TYPES"),
    ("app.api.v1.endpoints.files", "validate_media_type"),
    ("app.api.v1.endpoints.tags", "VALID_MEDIA_TYPES"),
    ("app.api.v1.endpoints.blocklist", "_TITLE_TABLES"),
    ("app.api.v1.endpoints.downloads", "_PROFILE_TABLE_MAP"),
    ("app.api.v1.endpoints.search", "_MANUAL_DOWNLOAD_TABLE"),
    ("app.services.rename_plan", "TABLE_MAP"),
    ("app.services.media_status", "MEDIA_TABLES"),
    ("app.services.seeding_rules", "_MEDIA_TABLES"),
    ("app.services.transcoding", "_MEDIA_TABLES"),
    ("app.services.notifications", "MEDIA_PATHS"),
    ("app.services.notifications", "mediaItemPath"),
    ("app.services.automation.search_engine", "_FOLDER_MEDIA_TYPE"),
    ("app.services.automation.search_engine", "_ITEM_TABLE"),
    ("app.services.indexers.search_context", "MEDIA_TYPE_SCOPE"),
    ("app.services.indexers.search_context", "SCOPES"),
    ("app.services.indexers.custom.common", "SCOPE_NAMES"),
    ("app.services.mesh.convergence", "MEDIA_IDS"),
    ("app.services.mesh.convergence", "MEDIA_ALIASES"),
    ("app.services.mesh.hints", "ITEMS"),
    ("app.services.mesh.hints", "EPISODES"),
    ("app.services.mesh.hints", "MEDIA_TYPES"),
    ("app.services.mesh.holds", "ITEM_TABLES"),
    ("app.tasks.manual_search", "_VIDEO_TYPES"),
    ("app.tasks.transcoding", "FILE_ROW_TABLES"),
]


@pytest.mark.parametrize("moduleName,attribute", REMOVED_COPIES)
def test_media_type_copies_are_gone(moduleName, attribute):
    assert not hasattr(importlib.import_module(moduleName), attribute)


def _calls(path: pathlib.Path, functionName: str):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name == functionName:
                yield node


def test_every_torrent_add_takes_its_category_from_the_media_type():
    """
    Manual downloads and re-adds used the media type key as the qBittorrent category, so a
    show landed in "show" while automatic downloads used "tv". Every add now reads the
    category from media_types.
    """
    checked = 0
    for path in APP_ROOT.rglob("*.py"):
        if "alembic" in path.parts or "download_clients" in path.parts:
            continue
        for call in _calls(path, "add_torrent"):
            for keyword in call.keywords:
                if keyword.arg != "category":
                    continue
                checked += 1
                source = ast.unparse(keyword.value)
                assert "media_types." in source or source == "category", f"{path.name}: category={source}"
    assert checked >= 6


def test_search_and_download_derives_its_category():
    from app.services.automation.search_engine import search_engine

    import inspect

    assert "category" not in inspect.signature(search_engine.search_and_download).parameters


def test_categories_match_the_indexer_search_names():
    assert {key: media_types.categoryOf(key) for key in ("movie", "show", "anime", "album", "music", "track")} == {
        "movie": "movies",
        "show": "tv",
        "anime": "anime",
        "album": "music",
        "music": "music",
        "track": "music",
    }
    assert media_types.categoryOf("artist") is None


def test_aliases_resolve_to_one_entry():
    assert media_types.get("tv") is media_types.SHOW
    assert media_types.get("Episode") is media_types.SHOW
    assert media_types.get("music") is media_types.ALBUM
    assert media_types.downloadType("track") is media_types.ALBUM
    assert media_types.downloadItemType("track") is None
    assert media_types.get("nonsense") is None


def test_scopes_are_shared_by_permissions_indexers_and_root_folders():
    from app.core.permissions import MEDIA_LIBRARY_PREFIXES, MEDIA_PERMISSION_PREFIX
    from app.services.indexers import search_context
    from app.schemas.root_folder import RootFolderBase

    assert MEDIA_LIBRARY_PREFIXES == list(media_types.SCOPES)
    assert MEDIA_PERMISSION_PREFIX["artist"] == "music"
    assert MEDIA_PERMISSION_PREFIX["tv"] == "shows"
    assert search_context.scopeFor("artist") == "music"
    assert search_context.scopeFor(None, "tv") == "shows"
    assert search_context.scopeFor(None) == "movies"
    literal = RootFolderBase.model_fields["media_type"].annotation
    assert set(literal.__args__) == set(media_types.SCOPES)


def test_item_paths_cover_every_type():
    assert media_types.itemPath("movie", 3) == "/movies/3"
    assert media_types.itemPath("album", 9) == "/music/album/9"
    assert media_types.itemPath("artist", 2) == "/music/artist/2"
    assert media_types.itemPath("manual", 1) is None
    assert media_types.itemPath("show", None) is None


def test_notifications_open_the_item_page_from_media_types():
    from app.services import notifications

    assert notifications.notificationUrl("new_download", {"media_type": "album", "media_id": 4}) == "/music/album/4"


def test_history_and_blocklist_rows_carry_their_item_url():
    from datetime import datetime

    from app.schemas.blocklist import BlocklistEntry
    from app.schemas.history import DownloadHistory

    now = datetime(2026, 11, 29)
    history = DownloadHistory(
        id=1,
        media_type="show",
        media_id=7,
        torrent_hash="a" * 40,
        torrent_title="Show S01",
        indexer="x",
        status="completed",
        progress=1,
        was_upgrade=False,
        started_at=now,
        created_at=now,
        updated_at=now,
    )
    assert history.model_dump()["item_url"] == "/shows/7"
    entry = BlocklistEntry(id=1, media_type="manual", media_id=0, release_title="x", blocked_at=now)
    assert entry.model_dump()["item_url"] is None
    assert entry.model_dump()["media_label"] == "Manual add"
    album = BlocklistEntry(id=2, media_type="album", media_id=5, release_title="x", blocked_at=now)
    assert album.model_dump()["media_label"] == "Album"
    assert album.model_dump()["item_url"] == "/music/album/5"


def test_media_types_endpoint_serves_the_catalog():
    from app.api.v1.endpoints import media_types as endpoint

    served = asyncio.run(endpoint.list_media_types(current_user=None))
    assert [entry["key"] for entry in served["media_types"]] == list(media_types.BY_KEY)
    assert [scope["id"] for scope in served["scopes"]] == list(media_types.SCOPES)
    assert served["scopes"][1] == {"id": "shows", "label": "TV Shows", "path": "/shows", "search_type": "show"}
    # The download client category each type adds torrents under, for the Add Torrent dropdown.
    assert {entry["key"]: entry["category"] for entry in served["media_types"]} == {
        key: media_types.categoryOf(key) for key in media_types.BY_KEY
    }


def test_file_and_episode_rows():
    assert media_types.fileRow("movie") == ("movies", "id")
    assert media_types.fileRow("show") == ("episodes", "show_id")
    assert media_types.episodeRow("anime") == ("anime_episodes", "anime_id")
    assert media_types.episodeRow("movie") is None


@pytest.mark.parametrize(
    "name, prefix",
    [
        ("movie", "movie"),
        ("movies", "movie"),
        ("tv", "show"),
        ("episode", "show"),
        ("anime", "anime"),
        ("album", "music"),
        ("track", "music"),
        ("artist", "music"),
        ("music", "music"),
        ("unknown", None),
    ],
)
def test_profile_prefix_names_the_settings_of_each_type(name, prefix):
    assert media_types.profilePrefix(name) == prefix


def test_profile_getters_read_one_column_per_type():
    from app.services.media_profile import MediaProfile

    profile = MediaProfile(
        id=1,
        name="p",
        movie_resolutions=["1080p"],
        movie_editions=["IMAX"],
        music_indexers=["YTS"],
        show_min_size=100,
    )
    assert profile.get_resolutions_for_type("movie") == ["1080p"]
    assert profile.get_editions_for_type("show") == []
    assert profile.get_indexers_for_type("album") == ["YTS"]
    assert profile.get_size_limits_for_type("tv") == (100 * 1024 * 1024, None)
    assert profile.get_codecs_for_type("album") == []
    assert ".flac" in profile.get_allowed_extensions_for_type("track")


def test_proactive_lists_cover_every_type_with_a_source():
    from app.services import proactive
    from app.services.mesh.records import PROACTIVE_TYPES

    assert set(proactive.LIST_SOURCES) == set(PROACTIVE_TYPES)
