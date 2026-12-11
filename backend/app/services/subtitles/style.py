"""
The subtitle style of a viewer profile.

viewer_profiles.subtitle_style holds {size, color, background, position}. A profile without
one, and any key it lacks, uses DEFAULT_STYLE.
"""

import json
import re
from typing import Any, Dict, Optional

SIZES = ("small", "medium", "large", "huge")
BACKGROUNDS = ("none", "shadow", "box")
POSITIONS = ("bottom", "raised")
COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")

DEFAULT_STYLE: Dict[str, str] = {"size": "medium", "color": "#ffffff", "background": "shadow", "position": "bottom"}


def storedStyle(value: Any) -> Dict[str, Any]:
    """A stored subtitle_style value as a dict, decoding JSON text from a connection without a JSON codec."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def validStyle(value: Dict[str, Any]) -> Dict[str, str]:
    """The keys of a stored style that hold allowed values."""
    allowed = {"size": SIZES, "background": BACKGROUNDS, "position": POSITIONS}
    valid = {key: value[key] for key, options in allowed.items() if value.get(key) in options}
    color = value.get("color")
    if isinstance(color, str) and COLOR_PATTERN.match(color):
        valid["color"] = color.lower()
    return valid


def profileStyle(profile: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """The full subtitle style of a viewer_profiles row."""
    return {**DEFAULT_STYLE, **validStyle(storedStyle((profile or {}).get("subtitle_style")))}


def mergedStyle(current: Any, changes: Dict[str, Any]) -> Dict[str, str]:
    """The style stored after a change. Keys sent as null go back to their default."""
    style = profileStyle({"subtitle_style": current})
    for key, value in changes.items():
        if key not in DEFAULT_STYLE:
            continue
        style[key] = DEFAULT_STYLE[key] if value is None else value
    return style
