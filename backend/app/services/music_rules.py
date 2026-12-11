"""
Smart playlist rules and their SQL.

A rule set is {match: "all" | "any", conditions: [{field, op, value}]}, the same shape as the
smart collections of Watch mode. validateRules returns a rule set in its normal form and
compileRules turns it into an SQL condition on one track card row of music_listening, so it
may read the track, its album, the profile's rating and progress, and the track's analysis.

Rating, liked, play count and last played belong to the profile the playlist is played by, so
one smart playlist lists different tracks for different listeners. Negating operators
(excludes, isNot, notWithin) negate the field's match, so a track never played passes
"last played notWithin 30". A track without analysis matches no mood or tempo condition.
"""

from datetime import datetime, timedelta
from typing import Any, Dict, List

from app.services.music_analysis import MOODS
from app.services.watch.rules import MATCH_MODES, RuleError, _boolean, _integer, _listMatch, _textValues, bind

TEXT_OPS = ("includes", "excludes")
NUMBER_OPS = ("is", "gte", "lte", "between")
FIELD_OPS: Dict[str, tuple] = {
    "genre": TEXT_OPS,
    "artist": TEXT_OPS,
    "album": TEXT_OPS,
    "year": ("is", "isNot", "gte", "lte", "between"),
    "rating": ("is", "gte", "lte", "unrated"),
    "liked": ("is",),
    "playCount": NUMBER_OPS,
    "lastPlayed": ("within", "notWithin", "never"),
    "addedDate": ("within", "notWithin"),
    "length": ("gte", "lte", "between"),
    "explicit": ("is",),
    "mood": TEXT_OPS,
    "tempo": ("gte", "lte", "between"),
}
SORTS = ("random", "added", "title", "artist", "album", "year", "playCount", "lastPlayed", "rating", "tempo", "energy")

MAX_CONDITIONS = 20
MIN_YEAR = 1870
MAX_YEAR = 2200
MAX_DAYS = 36500
MAX_PLAYS = 1_000_000
MAX_LENGTH_SECONDS = 24 * 3600
MIN_TEMPO = 20
MAX_TEMPO = 400
MAX_TRACK_LIMIT = 5000


# Validation


def _range(value: Any, low: int, high: int, label: str) -> List[int]:
    if not isinstance(value, list) or len(value) != 2:
        raise RuleError(f"A {label} range needs a lowest and a highest value.")
    first, last = (_integer(entry, low, high, label.capitalize()) for entry in value)
    if first > last:
        raise RuleError(f"The lowest {label} must not be above the highest.")
    return [first, last]


def _number(op: str, value: Any, low: int, high: int, label: str):
    if op == "between":
        return _range(value, low, high, label)
    return _integer(value, low, high, label.capitalize())


def _validateValue(fieldName: str, op: str, value: Any) -> Any:
    if fieldName in ("genre", "artist", "album"):
        return _textValues(value)
    if fieldName == "mood":
        values = [entry.lower() for entry in _textValues(value)]
        unknown = [entry for entry in values if entry not in MOODS]
        if unknown:
            raise RuleError(f"A mood is one of {', '.join(MOODS)}.")
        return values
    if fieldName == "year":
        return _number(op, value, MIN_YEAR, MAX_YEAR, "year")
    if fieldName == "rating":
        return None if op == "unrated" else _integer(value, 1, 5, "A rating")
    if fieldName in ("liked", "explicit"):
        return _boolean(value, "This condition")
    if fieldName == "playCount":
        return _number(op, value, 0, MAX_PLAYS, "play count")
    if fieldName in ("lastPlayed", "addedDate"):
        return None if op == "never" else _integer(value, 1, MAX_DAYS, "Days")
    if fieldName == "length":
        return _number(op, value, 0, MAX_LENGTH_SECONDS, "length")
    if fieldName == "tempo":
        return _number(op, value, MIN_TEMPO, MAX_TEMPO, "tempo")
    raise RuleError(f"Unknown field {fieldName}.")


def validateRules(raw: Any) -> Dict[str, Any]:
    """The rule set in its normal form. Raises RuleError with a plain reason when it cannot be used."""
    if not isinstance(raw, dict):
        raise RuleError("Rules must be an object with match and conditions.")
    match = raw.get("match", "all")
    if match not in MATCH_MODES:
        raise RuleError("Rules match all or any of their conditions.")
    conditions = raw.get("conditions")
    if not isinstance(conditions, list) or not conditions:
        raise RuleError("Rules need at least one condition.")
    if len(conditions) > MAX_CONDITIONS:
        raise RuleError(f"Rules take at most {MAX_CONDITIONS} conditions.")
    normalized = []
    for condition in conditions:
        if not isinstance(condition, dict):
            raise RuleError("Each condition is an object with field, op and value.")
        fieldName = condition.get("field")
        if fieldName not in FIELD_OPS:
            raise RuleError(f"Unknown field {fieldName}.")
        op = condition.get("op")
        if op not in FIELD_OPS[fieldName]:
            raise RuleError(f"{fieldName} takes the operators {', '.join(FIELD_OPS[fieldName])}.")
        normalized.append(
            {"field": fieldName, "op": op, "value": _validateValue(fieldName, op, condition.get("value"))}
        )
    return {"match": match, "conditions": normalized}


# Compiling


def _compare(expression: str, op: str, value: Any, params: List[Any], cast: str) -> str:
    if op == "between":
        return f"COALESCE({expression} BETWEEN {bind(params, value[0])}::{cast} AND {bind(params, value[1])}::{cast}, FALSE)"
    comparison = {"is": "=", "isNot": "=", "gte": ">=", "lte": "<="}[op]
    return f"COALESCE({expression} {comparison} {bind(params, value)}::{cast}, FALSE)"


def _positive(condition: Dict[str, Any], params: List[Any], now: datetime) -> str:
    fieldName, op, value = condition["field"], condition["op"], condition["value"]
    if fieldName == "genre":
        return f"COALESCE({_listMatch('al.genres', bind(params, [entry.lower() for entry in value]))}, FALSE)"
    if fieldName == "artist":
        names = bind(params, [entry.lower() for entry in value])
        return (
            f"(lower(COALESCE(t.artist_name, '')) = ANY({names}::text[]) "
            f"OR lower(COALESCE(al.artist_name, '')) = ANY({names}::text[]))"
        )
    if fieldName == "album":
        return f"lower(COALESCE(al.title, t.album_title, '')) = ANY({bind(params, [entry.lower() for entry in value])}::text[])"
    if fieldName == "mood":
        return f"COALESCE(ta.moods && {bind(params, value)}::text[], FALSE)"
    if fieldName == "year":
        return _compare("EXTRACT(YEAR FROM al.release_date)::int", op, value, params, "int")
    if fieldName == "rating":
        if op == "unrated":
            return "r.rating IS NULL"
        return _compare("r.rating", op, value, params, "int")
    if fieldName == "liked":
        return "COALESCE(r.liked, FALSE)"
    if fieldName == "explicit":
        return "COALESCE(t.explicit, FALSE)"
    if fieldName == "playCount":
        return _compare("COALESCE(wp.play_count, 0)", op, value, params, "int")
    if fieldName == "lastPlayed":
        if op == "never":
            return "COALESCE(wp.play_count, 0) = 0"
        return f"COALESCE(wp.last_watched_at >= {bind(params, now - timedelta(days=value))}::timestamp, FALSE)"
    if fieldName == "addedDate":
        return f"COALESCE(al.added_at >= {bind(params, now - timedelta(days=value))}::timestamp, FALSE)"
    if fieldName == "length":
        return _compare("t.duration", op, value, params, "int")
    if fieldName == "tempo":
        return _compare("ta.tempo", op, value, params, "float8")
    raise RuleError(f"Unknown field {fieldName}.")


def _negated(condition: Dict[str, Any]) -> bool:
    if condition["op"] in ("excludes", "isNot", "notWithin"):
        return True
    return condition["field"] in ("liked", "explicit") and condition["value"] is False


def compileRules(rules: Dict[str, Any], params: List[Any], now: datetime) -> str:
    """SQL for a validated rule set on a track card row. Parameters are appended to params."""
    parts = []
    for condition in rules["conditions"]:
        positive = _positive(condition, params, now)
        parts.append(f"NOT ({positive})" if _negated(condition) else positive)
    joiner = " AND " if rules.get("match", "all") == "all" else " OR "
    return "(" + joiner.join(f"({part})" for part in parts) + ")"


def orderFor(sort: str, seed: str) -> str:
    """ORDER BY text of a smart playlist sort. Random order is stable for one seed, such as one day."""
    if sort == "random":
        return f"md5(t.id::text || '{_seedText(seed)}'), t.id"
    return {
        "added": "al.added_at DESC NULLS LAST, t.album_id, t.disk_number NULLS FIRST, t.track_position NULLS FIRST, t.id",
        "title": "lower(t.title), t.id",
        "artist": "lower(t.artist_name) NULLS LAST, lower(COALESCE(al.title, t.album_title)), t.disk_number NULLS FIRST, t.track_position NULLS FIRST, t.id",
        "album": "lower(COALESCE(al.title, t.album_title)), t.disk_number NULLS FIRST, t.track_position NULLS FIRST, t.id",
        "year": "al.release_date DESC NULLS LAST, t.album_id, t.track_position NULLS FIRST, t.id",
        "playCount": "COALESCE(wp.play_count, 0) DESC, wp.last_watched_at DESC NULLS LAST, t.id",
        "lastPlayed": "wp.last_watched_at DESC NULLS LAST, t.id",
        "rating": "r.rating DESC NULLS LAST, COALESCE(r.liked, FALSE) DESC, t.id",
        "tempo": "ta.tempo NULLS LAST, t.id",
        "energy": "ta.energy DESC NULLS LAST, t.id",
    }[sort]


def _seedText(seed: str) -> str:
    """The seed with only characters safe inside an SQL string literal."""
    return "".join(character for character in seed if character.isalnum() or character in "-:")
