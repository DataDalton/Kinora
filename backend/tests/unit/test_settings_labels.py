"""Setting labels come from one rule, and internal rows such as the YTS crawl state stay out of the settings API."""

import pytest

from app.api.v1.endpoints import settings as settings_endpoint
from app.services.app_settings import INTERNAL_CATEGORY, settingLabel
from app.tasks import yts_sync


@pytest.mark.parametrize(
    "key, expected",
    [
        ("opensubtitles_api_key", "OpenSubtitles API Key"),
        ("rss_sync_interval", "RSS Sync Interval"),
        ("yts_sync_state", "YTS Sync State"),
        ("tmdb_api_key", "TMDB API Key"),
        ("jellyfin_url", "Jellyfin URL"),
        ("allow_user_registration", "Allow User Registration"),
        ("upgrade_search_interval", "Upgrade Search Interval"),
    ],
)
def test_setting_labels_spell_acronyms_and_brand_names(key, expected):
    assert settingLabel(key) == expected


class RecordingConn:
    """Answers fetch with fixed rows and records the query and its arguments."""

    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    async def fetch(self, query, *args):
        self.calls.append((query, args))
        return self.rows

    async def execute(self, query, *args):
        self.calls.append((query, args))


async def test_the_settings_list_leaves_out_internal_rows_and_carries_labels():
    conn = RecordingConn(
        [
            {
                "key": "rss_sync_interval",
                "value": "15",
                "category": "system",
                "description": "RSS feed sync interval in minutes",
                "is_encrypted": False,
                "value_type": "integer",
            }
        ]
    )
    groups = await settings_endpoint.get_all_settings(conn=conn, current_user=None)

    query, args = conn.calls[0]
    assert "category IS DISTINCT FROM $1" in query
    assert args == (INTERNAL_CATEGORY,)
    assert groups[0].settings[0].label == "RSS Sync Interval"


async def test_the_yts_crawl_state_is_saved_as_an_internal_row():
    conn = RecordingConn([])
    await yts_sync._save_state(conn, {"full_sync_done": False})

    query, args = conn.calls[0]
    assert args[0] == yts_sync.STATE_KEY
    assert args[2] == INTERNAL_CATEGORY
    # A row saved before under another category moves to the internal one on its next save.
    assert "category = EXCLUDED.category" in query
