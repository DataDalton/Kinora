"""
Player settings of a viewer profile and the override of one title.

viewer_profiles.player_settings holds the audio, picture and music settings a profile changed,
as a partial copy of DEFAULT_SETTINGS. show_preferences.player_settings holds a partial audio
and picture override for one show, anime or movie. Reading merges the stored values over the
defaults, and a session plays with the profile's settings with the title's override on top.
viewer_profiles.eq_presets holds the profile's saved equalizer presets.

Changes arrive as partial nested objects. A leaf sent as null goes back to its default and a
section sent as null drops every value stored in it. checkChanges raises PlayerSettingsError
for a key or a value outside the player contract, which the API answers with 422. Stored
values that no longer pass the checks are ignored when reading.
"""

import copy
import json
import math
import re
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence

SECTION_AUDIO = "audio"
SECTION_PICTURE = "picture"
SECTION_MUSIC = "music"
SECTIONS = (SECTION_AUDIO, SECTION_PICTURE, SECTION_MUSIC)
# A title overrides the audio and the picture. Music settings belong to the profile only.
TITLE_SECTIONS = (SECTION_AUDIO, SECTION_PICTURE)

# Band centers of the equalizer in Hz. The first band is a low shelf, the last a high shelf.
EQ_FREQUENCIES = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
EQ_MIN_GAIN = -12.0
EQ_MAX_GAIN = 12.0
EQ_PEAK_Q = 1.4
EQ_PRESETS: Dict[str, List[float]] = {
    "flat": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    "voice": [-3, -2, -1, 0, 2, 4, 4, 3, 1, 0],
    "bassBoost": [6, 5, 4, 2, 0, 0, 0, 0, 0, 0],
    "trebleBoost": [0, 0, 0, 0, 0, 1, 2, 4, 5, 6],
    "smallSpeakers": [-4, -3, -1, 1, 2, 3, 3, 2, 1, 0],
    "headphones": [3, 2, 1, 0, -1, 0, 1, 2, 3, 2],
    "lateNight": [-4, -3, -2, 0, 1, 3, 3, 2, 0, -1],
}
# Bands edited away from every named preset and not saved yet.
CUSTOM_PRESET = "custom"
# A saved preset is named by this prefix and the preset's id.
CUSTOM_PRESET_PREFIX = "custom:"
MAX_EQ_PRESETS = 20
PRESET_NAME_MAX_LENGTH = 40
PRESET_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

DIALOG_LEVELS = ("off", "low", "medium", "high")
NIGHT_LEVELS = ("off", "light", "strong")
DOWNMIX_MODES = ("auto", "stereo", "dialogStereo", "mono")
ASPECT_MODES = ("fit", "fill", "zoom", "stretch", "4:3", "16:9", "21:9")
REPEAT_MODES = ("off", "all", "one")

DEFAULT_SETTINGS: Dict[str, Dict[str, Any]] = {
    SECTION_AUDIO: {
        "dialog": "off",
        "night": "off",
        "leveling": False,
        "eq": {"preset": "flat", "bands": [float(gain) for gain in EQ_PRESETS["flat"]]},
        "boost": 100,
        "downmix": "auto",
        "balance": 0,
        "delayMs": 0,
        "keepSurroundOverArc": False,
    },
    SECTION_PICTURE: {"brightness": 0, "contrast": 0, "saturation": 0, "aspect": "fit"},
    SECTION_MUSIC: {"repeat": "off", "shuffle": False, "crossfadeSeconds": 0},
}
# Audio values the players leave out when they decide whether any processing is on.
UNPROCESSED_AUDIO_KEYS = ("leveling", "delayMs")


class PlayerSettingsError(ValueError):
    """A change outside the player contract. The message names the field."""


def _choice(options: Sequence[str]) -> Callable[[Any], Any]:
    def check(value: Any) -> Any:
        if value not in options:
            raise ValueError(f"must be one of {', '.join(options)}")
        return value

    return check


def _flag(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError("must be true or false")
    return value


def _whole(low: int, high: int, step: int = 1) -> Callable[[Any], int]:
    def check(value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"must be a whole number from {low} to {high}")
        if isinstance(value, float) and not (math.isfinite(value) and value.is_integer()):
            raise ValueError(f"must be a whole number from {low} to {high}")
        number = int(value)
        if number < low or number > high:
            raise ValueError(f"must be from {low} to {high}")
        if number % step:
            raise ValueError(f"must be a multiple of {step}")
        return number

    return check


def checkBands(value: Any) -> List[float]:
    """Ten equalizer gains in dB, each rounded to one decimal. Raises ValueError otherwise."""
    if not isinstance(value, list) or len(value) != len(EQ_FREQUENCIES):
        raise ValueError(f"must be a list of {len(EQ_FREQUENCIES)} gains")
    bands = []
    for gain in value:
        if isinstance(gain, bool) or not isinstance(gain, (int, float)) or not math.isfinite(gain):
            raise ValueError("must hold numbers")
        if gain < EQ_MIN_GAIN or gain > EQ_MAX_GAIN:
            raise ValueError(f"must hold gains from {EQ_MIN_GAIN:g} to {EQ_MAX_GAIN:g} dB")
        bands.append(round(float(gain), 1) + 0.0)
    return bands


def validPresetName(preset: Any) -> bool:
    """True for a named preset, the unsaved custom bands, or custom:<id> of a saved preset."""
    if not isinstance(preset, str):
        return False
    if preset in EQ_PRESETS or preset == CUSTOM_PRESET:
        return True
    return preset.startswith(CUSTOM_PRESET_PREFIX) and bool(
        PRESET_ID_PATTERN.match(preset[len(CUSTOM_PRESET_PREFIX) :])
    )


def _eq(value: Any) -> Dict[str, Any]:
    """An equalizer setting. A named preset sent without bands takes the preset's bands."""
    if not isinstance(value, dict):
        raise ValueError("must be an object with preset and bands")
    unknown = set(value) - {"preset", "bands"}
    if unknown:
        raise ValueError(f"has unknown keys {', '.join(sorted(unknown))}")
    preset = value.get("preset")
    if not validPresetName(preset):
        raise ValueError(
            f"preset must be one of {', '.join(EQ_PRESETS)}, {CUSTOM_PRESET} or {CUSTOM_PRESET_PREFIX}<id>"
        )
    if value.get("bands") is None:
        if preset not in EQ_PRESETS:
            raise ValueError("bands are needed for a custom preset")
        return {"preset": preset, "bands": [float(gain) for gain in EQ_PRESETS[preset]]}
    try:
        bands = checkBands(value["bands"])
    except ValueError as error:
        raise ValueError(f"bands {error}")
    return {"preset": preset, "bands": bands}


CHECKS: Dict[str, Dict[str, Callable[[Any], Any]]] = {
    SECTION_AUDIO: {
        "dialog": _choice(DIALOG_LEVELS),
        "night": _choice(NIGHT_LEVELS),
        "leveling": _flag,
        "eq": _eq,
        "boost": _whole(100, 200),
        "downmix": _choice(DOWNMIX_MODES),
        "balance": _whole(-100, 100),
        "delayMs": _whole(-2000, 2000, 25),
        "keepSurroundOverArc": _flag,
    },
    SECTION_PICTURE: {
        "brightness": _whole(-50, 50),
        "contrast": _whole(-50, 50),
        "saturation": _whole(-100, 100),
        "aspect": _choice(ASPECT_MODES),
    },
    SECTION_MUSIC: {
        "repeat": _choice(REPEAT_MODES),
        "shuffle": _flag,
        "crossfadeSeconds": _whole(0, 12),
    },
}


def storedValue(value: Any) -> Any:
    """A stored JSONB value, decoding JSON text from a connection without a JSON codec."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def checkSection(section: str, values: Any, field: Optional[str] = None) -> Dict[str, Any]:
    """
    The checked values of one section, nulls kept. Raises PlayerSettingsError for anything else,
    naming the section as field, playerSettings.<section> by default.
    """
    field = field or f"playerSettings.{section}"
    if not isinstance(values, dict):
        raise PlayerSettingsError(f"{field} must be an object.")
    checked: Dict[str, Any] = {}
    for key, value in values.items():
        check = CHECKS[section].get(key)
        if check is None:
            raise PlayerSettingsError(f"{field}.{key} is not a player setting.")
        if value is None:
            checked[key] = None
            continue
        try:
            checked[key] = check(value)
        except ValueError as error:
            raise PlayerSettingsError(f"{field}.{key} {error}.")
    return checked


def checkChanges(changes: Any, sections: Sequence[str] = SECTIONS) -> Dict[str, Optional[Dict[str, Any]]]:
    """
    The checked form of a partial change. A section or leaf sent as null stays null, which
    resets it. Raises PlayerSettingsError for an unknown key, a section outside sections, or a
    value outside its range.
    """
    if not isinstance(changes, dict):
        raise PlayerSettingsError("playerSettings must be an object.")
    checked: Dict[str, Optional[Dict[str, Any]]] = {}
    for section, values in changes.items():
        if section not in sections:
            allowed = ", ".join(sections)
            raise PlayerSettingsError(f"playerSettings.{section} can't be set here. Use {allowed}.")
        checked[section] = None if values is None else checkSection(section, values)
    return checked


def validStored(value: Any, sections: Sequence[str] = SECTIONS) -> Dict[str, Dict[str, Any]]:
    """The values of a stored partial object that still pass the checks."""
    value = storedValue(value)
    if not isinstance(value, dict):
        return {}
    valid: Dict[str, Dict[str, Any]] = {}
    for section in sections:
        values = value.get(section)
        if not isinstance(values, dict):
            continue
        kept = {}
        for key, item in values.items():
            check = CHECKS[section].get(key)
            if check is None or item is None:
                continue
            try:
                kept[key] = check(item)
            except ValueError:
                continue
        if kept:
            valid[section] = kept
    return valid


def mergeStored(
    current: Any, changes: Dict[str, Optional[Dict[str, Any]]], sections: Sequence[str] = SECTIONS
) -> Optional[Dict[str, Dict[str, Any]]]:
    """The partial object stored after a checked change, or None when nothing is left to store."""
    stored = validStored(current, sections)
    for section, values in changes.items():
        if values is None:
            stored.pop(section, None)
            continue
        kept = stored.setdefault(section, {})
        for key, value in values.items():
            if value is None:
                kept.pop(key, None)
            else:
                kept[key] = value
        if not kept:
            stored.pop(section, None)
    return stored or None


def _overlay(base: Dict[str, Dict[str, Any]], partial: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    merged = copy.deepcopy(base)
    for section, values in partial.items():
        merged[section].update(copy.deepcopy(values))
    return merged


def fullSettings(stored: Any) -> Dict[str, Dict[str, Any]]:
    """Every setting, the stored values of a profile over the defaults."""
    return _overlay(DEFAULT_SETTINGS, validStored(stored))


def titleOverride(stored: Any) -> Optional[Dict[str, Dict[str, Any]]]:
    """The audio and picture override stored for a title, or None when it has none."""
    return validStored(stored, TITLE_SECTIONS) or None


def effectiveSettings(profileStored: Any, titleStored: Any) -> Dict[str, Dict[str, Any]]:
    """The settings a session plays with, the profile's settings with the title's override on top."""
    return _overlay(fullSettings(profileStored), validStored(titleStored, TITLE_SECTIONS))


def audioSettings(values: Any) -> Dict[str, Any]:
    """
    A full audio section from a partial one, the given values over the defaults. Raises
    PlayerSettingsError the way checkChanges does, naming the field serverAudio.
    """
    if not isinstance(values, dict):
        raise PlayerSettingsError("serverAudio must be an object.")
    checked = checkSection(SECTION_AUDIO, values, field="serverAudio").items()
    audio = copy.deepcopy(DEFAULT_SETTINGS[SECTION_AUDIO])
    audio.update({key: value for key, value in checked if value is not None})
    return audio


def audioProcessingOff(audio: Dict[str, Any]) -> bool:
    """True when every audio value that changes the sound, leveling and delay aside, is at its default."""
    defaults = DEFAULT_SETTINGS[SECTION_AUDIO]
    for key, default in defaults.items():
        if key in UNPROCESSED_AUDIO_KEYS or key == "keepSurroundOverArc":
            continue
        value = audio.get(key, default)
        if key == "eq":
            if any(float(gain) != 0.0 for gain in (value or default).get("bands") or []):
                return False
            continue
        if value != default:
            return False
    return True


# Saved equalizer presets


def checkPresets(value: Any) -> List[Dict[str, Any]]:
    """
    The checked list of saved equalizer presets. A preset without an id gets a new one. Raises
    PlayerSettingsError for more than MAX_EQ_PRESETS presets, a repeated id, a name outside 1 to
    PRESET_NAME_MAX_LENGTH characters, or bands outside the equalizer's range.
    """
    if not isinstance(value, list):
        raise PlayerSettingsError("eqPresets must be a list.")
    if len(value) > MAX_EQ_PRESETS:
        raise PlayerSettingsError(f"eqPresets holds at most {MAX_EQ_PRESETS} presets.")
    presets: List[Dict[str, Any]] = []
    seen = set()
    for position, preset in enumerate(value):
        field = f"eqPresets[{position}]"
        if not isinstance(preset, dict):
            raise PlayerSettingsError(f"{field} must be an object with id, name and bands.")
        unknown = set(preset) - {"id", "name", "bands"}
        if unknown:
            raise PlayerSettingsError(f"{field} has unknown keys {', '.join(sorted(unknown))}.")
        presetId = preset.get("id")
        if presetId is None:
            presetId = uuid.uuid4().hex[:12]
        if not isinstance(presetId, str) or not PRESET_ID_PATTERN.match(presetId):
            raise PlayerSettingsError(f"{field}.id must hold 1 to 64 letters, digits, - or _.")
        if presetId in seen:
            raise PlayerSettingsError(f"{field}.id repeats another preset's id.")
        seen.add(presetId)
        name = preset.get("name")
        name = name.strip() if isinstance(name, str) else ""
        if not name or len(name) > PRESET_NAME_MAX_LENGTH:
            raise PlayerSettingsError(f"{field}.name must have 1 to {PRESET_NAME_MAX_LENGTH} characters.")
        try:
            bands = checkBands(preset.get("bands"))
        except ValueError as error:
            raise PlayerSettingsError(f"{field}.bands {error}.")
        presets.append({"id": presetId, "name": name, "bands": bands})
    return presets


def storedPresets(value: Any) -> List[Dict[str, Any]]:
    """The saved presets of a profile row, leaving out any that no longer pass the checks."""
    value = storedValue(value)
    if not isinstance(value, list):
        return []
    presets = []
    for preset in value:
        try:
            presets += checkPresets([preset])
        except PlayerSettingsError:
            continue
    return presets[:MAX_EQ_PRESETS]
