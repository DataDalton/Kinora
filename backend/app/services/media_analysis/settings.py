"""
The media analysis switch.

media_analysis_enabled turns the automatic analysis on or off, on by default. While it is on,
the passes look for intros, recaps and credits, make seek bar thumbnails and measure music
whenever the background work governor gives them room, see app.services.background.governor.
An admin's request for one item or for a pass now runs whatever the switch says.
"""

from typing import Any, Dict

ENABLED_KEY = "media_analysis_enabled"
TRUE_VALUES = frozenset({"true", "1", "yes", "on"})
FALSE_VALUES = frozenset({"false", "0", "no", "off"})

MEDIA_ANALYSIS_SETTINGS: Dict[str, Dict[str, Any]] = {
    ENABLED_KEY: {
        "value": "true",
        "value_type": "boolean",
        "category": "playback",
        "description": (
            "Finds intros, recaps and credits, makes seek bar thumbnails and measures music on its own "
            "whenever the server has room."
        ),
    },
}


def validateEnabled(value: str) -> str:
    """The stored form of a media_analysis_enabled value. Raises ValueError for anything else."""
    text = str(value).strip().lower()
    if text in TRUE_VALUES:
        return "true"
    if text in FALSE_VALUES:
        return "false"
    raise ValueError("Media analysis is either on or off.")


def isEnabled(value: Any) -> bool:
    return value is None or str(value).strip().lower() not in FALSE_VALUES


async def analysisEnabled(conn) -> bool:
    return isEnabled(await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", ENABLED_KEY))
