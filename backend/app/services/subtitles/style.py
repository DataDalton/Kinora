"""
The subtitle style of a viewer profile.

viewer_profiles.subtitle_style holds {size, color, background, position, font, sizePercent,
positionPercent, horizontalPercent, boxColor, boxOpacity}. A profile without one, and any key it lacks, uses DEFAULT_STYLE.

sizePercent overrides the size preset and positionPercent the position preset. Each is null
while the preset applies. positionPercent is the distance of the subtitle from the bottom edge
as a percent of the picture height.

horizontalPercent is where the center of the subtitle text sits, as a percent of the picture
width from the left edge. Null keeps the text centered.

boxColor and boxOpacity draw the box behind the text while background is box. The opacity is a
percent, where zero is see-through.
"""

import json
import re
from typing import Any, Dict, Optional

SIZES = ("small", "medium", "large", "huge")
BACKGROUNDS = ("none", "shadow", "box")
POSITIONS = ("bottom", "raised")
FONTS = ("default", "serif", "mono", "rounded", "condensed")
COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")
SIZE_PERCENT_RANGE = (50, 300)
POSITION_PERCENT_RANGE = (0, 100)
HORIZONTAL_PERCENT_RANGE = (0, 100)
BOX_OPACITY_RANGE = (0, 100)

DEFAULT_STYLE: Dict[str, Any] = {
    "size": "medium",
    "color": "#ffffff",
    "background": "shadow",
    "position": "bottom",
    "font": "default",
    "sizePercent": None,
    "positionPercent": None,
    "horizontalPercent": None,
    "boxColor": "#000000",
    "boxOpacity": 75,
}


def storedStyle(value: Any) -> Dict[str, Any]:
    """A stored subtitle_style value as a dict, decoding JSON text from a connection without a JSON codec."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def inRange(value: Any, bounds: tuple) -> bool:
    """Whether value is a whole number within bounds, both ends included."""
    return isinstance(value, int) and not isinstance(value, bool) and bounds[0] <= value <= bounds[1]


def validStyle(value: Dict[str, Any]) -> Dict[str, Any]:
    """The keys of a stored style that hold allowed values."""
    allowed = {"size": SIZES, "background": BACKGROUNDS, "position": POSITIONS, "font": FONTS}
    valid = {key: value[key] for key, options in allowed.items() if value.get(key) in options}
    for key in ("color", "boxColor"):
        color = value.get(key)
        if isinstance(color, str) and COLOR_PATTERN.match(color):
            valid[key] = color.lower()
    for key, bounds in (
        ("sizePercent", SIZE_PERCENT_RANGE),
        ("positionPercent", POSITION_PERCENT_RANGE),
        ("horizontalPercent", HORIZONTAL_PERCENT_RANGE),
        ("boxOpacity", BOX_OPACITY_RANGE),
    ):
        if inRange(value.get(key), bounds):
            valid[key] = value[key]
    return valid


def profileStyle(profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The full subtitle style of a viewer_profiles row."""
    return {**DEFAULT_STYLE, **validStyle(storedStyle((profile or {}).get("subtitle_style")))}


def mergedStyle(current: Any, changes: Dict[str, Any]) -> Dict[str, Any]:
    """The style stored after a change. Keys sent as null go back to their default."""
    style = profileStyle({"subtitle_style": current})
    for key, value in changes.items():
        if key not in DEFAULT_STYLE:
            continue
        style[key] = DEFAULT_STYLE[key] if value is None else value
    return style
