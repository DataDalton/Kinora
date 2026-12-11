"""
Smart collection rules and their SQL.

A rule set is {match: "all" | "any", conditions: [{field, op, value}]}. validateRules checks a
rule set from a request and returns it in its normal form, and compileRules turns it into an SQL
condition on one row of a library table (movies, shows, anime or albums) with its parameters
appended to a shared list, so one statement can hold the condition of every media type.

A field that does not apply to a media type, such as a TMDB collection on a show, never
matches it. Negating operators (excludes, isNot) negate the field's match, so an album without
keywords passes "keyword excludes christmas". Fields about video files (resolution, hdr) never
match albums under any operator.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from app.services import profiles

# Library item types a collection holds, their tables and their libraries.
DETAIL_TYPES = ("movie", "show", "anime", "album")
TABLES = {"movie": "movies", "show": "shows", "anime": "anime", "album": "albums"}
SCOPES = {"movie": "movies", "show": "shows", "anime": "anime", "album": "music"}
VIDEO_TYPES = ("movie", "show", "anime")

MATCH_MODES = ("all", "any")
TEXT_OPS = ("includes", "excludes")
FIELD_OPS: Dict[str, Tuple[str, ...]] = {
    "genre": TEXT_OPS,
    "keyword": TEXT_OPS,
    "studio": TEXT_OPS,
    "director": TEXT_OPS,
    "decade": ("is", "isNot"),
    "year": ("is", "isNot", "gte", "lte", "between"),
    "resolution": ("is", "gte", "lte"),
    "hdr": ("is",),
    "addedWithinDays": ("within",),
    "mediaType": ("is", "isNot"),
    "certificationMaxAge": ("lte",),
    "unwatchedInStartedSeries": ("is",),
    "tmdbCollection": ("is",),
}
# Operators a request may send under another name.
OP_ALIASES = {"addedWithinDays": {"lte": "within", "is": "within"}}

# Vertical resolution of each resolution value, the tier a file is counted in.
RESOLUTIONS = {"2160p": 2160, "1080p": 1080, "720p": 720, "480p": 480}

MAX_CONDITIONS = 20
MAX_TEXT_VALUES = 20
MAX_TEXT_LENGTH = 100
MIN_YEAR = 1870
MAX_YEAR = 2200
MAX_ADDED_DAYS = 3650
MAX_AGE = 21


class RuleError(ValueError):
    """A rule set a request sent that cannot be used, with a plain reason."""


@dataclass
class RuleContext:
    """
    What a compiled rule reads besides the row. profileId is None when no profile applies.
    region is the release region, which each item's stored age_rating already follows.
    """

    now: datetime
    profileId: Optional[int] = None
    region: str = profiles.DEFAULT_REGION


# Validation


def _textValues(value: Any) -> List[str]:
    values = value if isinstance(value, list) else [value]
    cleaned = []
    for entry in values:
        if not isinstance(entry, str) or not entry.strip():
            raise RuleError("Text conditions need one or more words.")
        text = entry.strip()[:MAX_TEXT_LENGTH]
        if text.lower() not in [existing.lower() for existing in cleaned]:
            cleaned.append(text)
    if not cleaned:
        raise RuleError("Text conditions need one or more words.")
    if len(cleaned) > MAX_TEXT_VALUES:
        raise RuleError(f"A condition takes at most {MAX_TEXT_VALUES} words.")
    return cleaned


def _integer(value: Any, low: int, high: int, label: str) -> int:
    if isinstance(value, bool):
        raise RuleError(f"{label} must be a whole number.")
    try:
        number = int(value)
    except TypeError, ValueError:
        raise RuleError(f"{label} must be a whole number.")
    if isinstance(value, float) and value != number:
        raise RuleError(f"{label} must be a whole number.")
    if number < low or number > high:
        raise RuleError(f"{label} must be between {low} and {high}.")
    return number


def _boolean(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise RuleError(f"{label} must be true or false.")
    return value


def _decade(value: Any) -> int:
    if isinstance(value, str) and value.strip().lower().endswith("s"):
        value = value.strip()[:-1]
    year = _integer(value, MIN_YEAR, MAX_YEAR, "A decade")
    if year % 10:
        raise RuleError("A decade is a year ending in 0, such as 1990.")
    return year


def _validateValue(fieldName: str, op: str, value: Any) -> Any:
    if fieldName in ("genre", "keyword", "studio", "director"):
        return _textValues(value)
    if fieldName == "decade":
        return _decade(value)
    if fieldName == "year":
        if op == "between":
            if not isinstance(value, list) or len(value) != 2:
                raise RuleError("A year range needs a first and a last year.")
            first, last = (_integer(entry, MIN_YEAR, MAX_YEAR, "A year") for entry in value)
            if first > last:
                raise RuleError("The first year of a range must not be after the last year.")
            return [first, last]
        return _integer(value, MIN_YEAR, MAX_YEAR, "A year")
    if fieldName == "resolution":
        if value not in RESOLUTIONS:
            raise RuleError(f"A resolution is one of {', '.join(RESOLUTIONS)}.")
        return value
    if fieldName in ("hdr", "unwatchedInStartedSeries"):
        return _boolean(value, "This condition")
    if fieldName == "addedWithinDays":
        return _integer(value, 1, MAX_ADDED_DAYS, "Days")
    if fieldName == "mediaType":
        values = value if isinstance(value, list) else [value]
        if not values or any(entry not in DETAIL_TYPES for entry in values):
            raise RuleError(f"A media type is one of {', '.join(DETAIL_TYPES)}.")
        return list(dict.fromkeys(values))
    if fieldName == "certificationMaxAge":
        return _integer(value, 0, MAX_AGE, "An age")
    if fieldName == "tmdbCollection":
        return _integer(value, 1, 2**31 - 1, "A TMDB collection")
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
        op = OP_ALIASES.get(fieldName, {}).get(op, op)
        if op not in FIELD_OPS[fieldName]:
            raise RuleError(f"{fieldName} takes the operators {', '.join(FIELD_OPS[fieldName])}.")
        normalized.append(
            {"field": fieldName, "op": op, "value": _validateValue(fieldName, op, condition.get("value"))}
        )
    return {"match": match, "conditions": normalized}


def usesProfile(rules: Optional[Dict[str, Any]]) -> bool:
    """True when the rules read the viewing profile's progress, so their matches differ per profile."""
    return any(
        condition.get("field") == "unwatchedInStartedSeries" for condition in (rules or {}).get("conditions", [])
    )


# SQL pieces shared with the cards


def bind(params: List[Any], value: Any) -> str:
    """Append a parameter and return its placeholder."""
    params.append(value)
    return f"${len(params)}"


def yearSql(mediaType: str, alias: str) -> str:
    """The item's year as an integer expression."""
    if mediaType == "show":
        return f"EXTRACT(YEAR FROM {alias}.first_air_date)::int"
    if mediaType == "anime":
        return f"COALESCE({alias}.season_year, EXTRACT(YEAR FROM {alias}.release_date)::int)"
    return f"EXTRACT(YEAR FROM {alias}.release_date)::int"


def addedAtSql(mediaType: str, alias: str) -> str:
    """When the item's newest file arrived, else when the item was added, as triggers keep it in added_at."""
    return f"{alias}.added_at"


def resolutionTierSql(expression: str) -> str:
    """
    The resolution tier of a file as 2160, 1080, 720 or 480, from WIDTHxHEIGHT or a label such as
    2160p. Width counts as well as height, so a widescreen film cropped below the full height
    keeps its tier. NULL when unknown.
    """
    width = f"split_part({expression}, 'x', 1)::int"
    height = f"split_part({expression}, 'x', 2)::int"
    return (
        f"(CASE WHEN {expression} ~ '^[0-9]{{2,5}}x[0-9]{{2,5}}$' THEN "
        f"CASE WHEN {width} >= 3200 OR {height} >= 2000 THEN 2160 "
        f"WHEN {width} >= 1800 OR {height} >= 1000 THEN 1080 "
        f"WHEN {width} >= 1200 OR {height} >= 700 THEN 720 ELSE 480 END "
        f"WHEN {expression} ~* '2160|4k|uhd' THEN 2160 "
        f"WHEN {expression} ~ '1080' THEN 1080 "
        f"WHEN {expression} ~ '720' THEN 720 "
        f"WHEN {expression} ~* '480|576|sd' THEN 480 END)"
    )


def hdrFileSql(files: str) -> str:
    """
    True when the media_files row aliased files holds HDR video. A probed file names its format in
    hdr_type, where SDR means none, and a file probed before hdr_type existed has only the hdr flag.
    """
    return f"({files}.hdr OR COALESCE({files}.hdr_type, 'SDR') <> 'SDR')"


def dolbyVisionFileSql(files: str) -> str:
    """True when the media_files row aliased files holds Dolby Vision video."""
    return f"({files}.hdr_type = 'DV' OR {files}.dv_profile IS NOT NULL)"


def fileMatch(mediaType: str, alias: str, condition: str) -> str:
    """True when a file of the item matches condition, where {file} stands for the media_files alias."""
    return _fileMatch(mediaType, alias, condition)


def _listMatch(column: str, placeholder: str) -> str:
    """
    True when a JSONB list of names or {name} objects holds one of the lower case names in
    placeholder. name_keys gives the lower case names, and GIN indexes on name_keys(genres)
    and name_keys(keywords) serve the genre and keyword lists.
    """
    return f"name_keys({column}) && {placeholder}::text[]"


def _fileMatch(mediaType: str, alias: str, condition: str) -> str:
    files = f"{alias}_file"
    return (
        f"EXISTS (SELECT 1 FROM media_files {files} WHERE {files}.media_type = '{mediaType}' "
        f"AND {files}.media_id = {alias}.id AND {condition.replace('{file}', files)})"
    )


def _startedUnwatched(mediaType: str, alias: str, profilePlaceholder: str) -> str:
    """A show or anime the profile played an episode of and that has an unwatched episode with a file."""
    episodes, episodeType, parent = (
        ("episodes", "episode", "show_id") if mediaType == "show" else ("anime_episodes", "anime_episode", "anime_id")
    )
    started, open_, progress = f"{alias}_started", f"{alias}_open", f"{alias}_seen"
    return (
        f"(EXISTS (SELECT 1 FROM {episodes} {started} JOIN watch_progress {progress} "
        f"ON {progress}.profile_id = {profilePlaceholder} AND {progress}.media_type = '{episodeType}' "
        f"AND {progress}.media_id = {started}.id WHERE {started}.{parent} = {alias}.id) "
        f"AND EXISTS (SELECT 1 FROM {episodes} {open_} WHERE {open_}.{parent} = {alias}.id AND {open_}.has_file "
        f"AND NOT EXISTS (SELECT 1 FROM watch_progress {progress} WHERE {progress}.profile_id = {profilePlaceholder} "
        f"AND {progress}.media_type = '{episodeType}' AND {progress}.media_id = {open_}.id AND {progress}.watched)))"
    )


# Compiling

# Columns holding each list field per media type. A missing entry never matches.
LIST_COLUMNS = {
    "genre": {"movie": "genres", "show": "genres", "anime": "genres", "album": "genres"},
    "keyword": {"movie": "keywords", "show": "keywords", "anime": "keywords"},
    "studio": {"movie": "studios", "show": "studios", "anime": "studios"},
    "director": {"movie": "directors", "show": "directors", "anime": "directors"},
}


def _positive(condition: Dict[str, Any], mediaType: str, alias: str, params: List[Any], context: RuleContext) -> str:
    """SQL that holds when the item has what the condition names, before any negation."""
    fieldName, op, value = condition["field"], condition["op"], condition["value"]
    if fieldName in LIST_COLUMNS:
        lowered = [entry.lower() for entry in value]
        column = LIST_COLUMNS[fieldName].get(mediaType)
        if fieldName == "studio" and mediaType == "album":
            return f"lower({alias}.label) = ANY({bind(params, lowered)}::text[])"
        if column is None:
            return "FALSE"
        return _listMatch(f"{alias}.{column}", bind(params, lowered))
    if fieldName == "decade":
        year = yearSql(mediaType, alias)
        return f"({year} >= {bind(params, value)}::int AND {year} < {bind(params, value + 10)}::int)"
    if fieldName == "year":
        year = yearSql(mediaType, alias)
        if op == "between":
            return f"({year} BETWEEN {bind(params, value[0])}::int AND {bind(params, value[1])}::int)"
        comparison = {"is": "=", "isNot": "=", "gte": ">=", "lte": "<="}[op]
        return f"COALESCE({year} {comparison} {bind(params, value)}::int, FALSE)"
    if fieldName == "resolution":
        if mediaType not in VIDEO_TYPES:
            return "FALSE"
        comparison = {"is": "=", "gte": ">=", "lte": "<="}[op]
        tier = resolutionTierSql("{file}.resolution")
        return _fileMatch(mediaType, alias, f"{tier} {comparison} {bind(params, RESOLUTIONS[value])}::int")
    if fieldName == "hdr":
        if mediaType not in VIDEO_TYPES:
            return "FALSE"
        return _fileMatch(mediaType, alias, hdrFileSql("{file}"))
    if fieldName == "addedWithinDays":
        since = context.now - timedelta(days=value)
        return f"{addedAtSql(mediaType, alias)} >= {bind(params, since)}::timestamp"
    if fieldName == "mediaType":
        return "TRUE" if mediaType in value else "FALSE"
    if fieldName == "certificationMaxAge":
        if mediaType == "album":
            return "TRUE" if value >= 18 else profiles._explicitCondition(alias)
        return profiles._ageCondition(alias, bind(params, value))
    if fieldName == "unwatchedInStartedSeries":
        if mediaType not in ("show", "anime") or context.profileId is None:
            return "FALSE"
        return _startedUnwatched(mediaType, alias, f"{bind(params, context.profileId)}::int")
    if fieldName == "tmdbCollection":
        if mediaType != "movie":
            return "FALSE"
        return f"{alias}.collection_id = {bind(params, value)}::int"
    raise RuleError(f"Unknown field {fieldName}.")


def _negated(condition: Dict[str, Any]) -> bool:
    if condition["op"] in ("excludes", "isNot"):
        return True
    return condition["field"] in ("hdr", "unwatchedInStartedSeries") and condition["value"] is False


def compileCondition(
    condition: Dict[str, Any], mediaType: str, alias: str, params: List[Any], context: RuleContext
) -> str:
    """SQL for one validated condition on a row of the media type's table aliased alias."""
    if condition["field"] in ("resolution", "hdr") and mediaType not in VIDEO_TYPES:
        return "FALSE"
    positive = _positive(condition, mediaType, alias, params, context)
    if not _negated(condition):
        return positive
    if positive in ("TRUE", "FALSE"):
        return "FALSE" if positive == "TRUE" else "TRUE"
    return f"NOT ({positive})"


def compileRules(rules: Dict[str, Any], mediaType: str, alias: str, params: List[Any], context: RuleContext) -> str:
    """
    SQL for a validated rule set on a row of the media type's table aliased alias. Parameters
    are appended to params. Returns the literal TRUE or FALSE when the result does not depend on the row.
    """
    start = len(params)
    parts = []
    for condition in rules["conditions"]:
        mark = len(params)
        sql = compileCondition(condition, mediaType, alias, params, context)
        if sql in ("TRUE", "FALSE"):
            del params[mark:]
        parts.append(sql)
    every = rules.get("match", "all") == "all"
    absorbing, neutral = ("FALSE", "TRUE") if every else ("TRUE", "FALSE")
    kept = [part for part in parts if part != neutral]
    if absorbing in parts or not kept:
        # A literal result leaves no placeholder behind, so its parameters go too.
        del params[start:]
        return absorbing if absorbing in parts else neutral
    if len(kept) == 1:
        return kept[0]
    return "(" + (" AND " if every else " OR ").join(f"({part})" for part in kept) + ")"


def ruleMediaTypes(rules: Dict[str, Any]) -> List[str]:
    """The media types the rules can match at all, in DETAIL_TYPES order."""
    context = RuleContext(now=datetime(2000, 1, 1), profileId=0)
    matched = []
    for mediaType in DETAIL_TYPES:
        if compileRules(rules, mediaType, "item", [], context) != "FALSE":
            matched.append(mediaType)
    return matched
