"""
Watch collections.

A collection is manual (its items are picked by hand and kept in collection_items), smart (its
items match a rule set), a franchise (the movies of one TMDB collection, by rule) or seasonal
(a rule set shown only between two days of the year). Kinora keeps system collections itself
through maintainSystemCollections, which the daily collection upkeep job runs.

Item pages of a rule based collection evaluate its rules live, so new library items show at
once. The matches are also stored in collection_items by refreshItems, on every change of the
collection and by the daily job, which keeps listing collections with their counts and finding
the collections of one item to single queries. Rules that read the viewing profile's progress
are evaluated live everywhere and store no items.
"""

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

import asyncpg

from app.services import profiles
from app.services.watch import cards as watchCards
from app.services.watch.cards import ALIASES, ORDERS, Viewer, itemsUnion
from app.services.watch.rules import (
    DETAIL_TYPES,
    SCOPES,
    TABLES,
    VIDEO_TYPES,
    RuleContext,
    compileRules,
    ruleMediaTypes,
    usesProfile,
    validateRules,
    yearSql,
)

logger = logging.getLogger(__name__)

KINDS = ("manual", "smart", "franchise", "seasonal")
RULE_KINDS = ("smart", "franchise", "seasonal")
# Collections one profile may pin to its Watch home.
MAX_PINNED = 20
# Items a manual collection holds at most.
MAX_MANUAL_ITEMS = 1000
NAME_MAX_LENGTH = 255
# Items read to find a collection's artwork when it has none of its own.
ARTWORK_ITEMS = 10

# Default item order of each kind.
DEFAULT_SORTS = {"manual": "manual", "smart": "added", "franchise": "year", "seasonal": "rating"}

# System collections. A decade collection exists once that many items with a file fall in it.
DECADE_MIN_ITEMS = 10
# A TMDB movie series becomes a franchise collection once this many of its movies have a file.
FRANCHISE_MIN_MOVIES = 1
FRANCHISE_PREFIX = "franchise:"
DECADE_PREFIX = "decade:"
SYSTEM_RULE_COLLECTIONS = (
    {
        "key": "added-this-month",
        "name": "Added This Month",
        "description": "Everything that arrived in the last 30 days.",
        "kind": "smart",
        "sort": "added",
        "rules": {"match": "all", "conditions": [{"field": "addedWithinDays", "op": "within", "value": 30}]},
    },
    {
        "key": "seasonal:christmas",
        "name": "Christmas",
        "description": "Christmas movies and specials, shown through December.",
        "kind": "seasonal",
        "sort": "rating",
        "seasonalStart": "12-01",
        "seasonalEnd": "12-31",
        "rules": {"match": "any", "conditions": [{"field": "keyword", "op": "includes", "value": ["christmas"]}]},
    },
    {
        "key": "seasonal:halloween",
        "name": "Halloween",
        "description": "Halloween and horror, shown through October.",
        "kind": "seasonal",
        "sort": "rating",
        "seasonalStart": "10-01",
        "seasonalEnd": "10-31",
        "rules": {
            "match": "any",
            "conditions": [
                {"field": "keyword", "op": "includes", "value": ["halloween", "horror"]},
                {"field": "genre", "op": "includes", "value": ["horror"]},
            ],
        },
    },
)

# Collection columns every read returns.
_COLUMNS = (
    "c.id, c.name, c.description, c.kind, c.rules, c.seasonal_start, c.seasonal_end, c.is_system, c.sort, "
    "c.system_key, c.poster_path, c.backdrop_path, c.tmdb_collection_id"
)


class CollectionError(ValueError):
    """A collection change that cannot be made, with a plain reason and an HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# Seasonal windows


def parseDay(value: Any) -> Tuple[int, int]:
    """Month and day of an MM-DD value. Raises CollectionError when it is not a calendar day."""
    try:
        month, day = (int(part) for part in str(value).split("-"))
        date(2000, month, day)
    except TypeError, ValueError:
        raise CollectionError("Seasonal days are written as MM-DD, such as 12-01.")
    if len(str(value)) != 5:
        raise CollectionError("Seasonal days are written as MM-DD, such as 12-01.")
    return month, day


def inSeason(collection: Dict[str, Any], today: date) -> bool:
    """True when today lies in the collection's window, which may run past the new year. Always true outside seasonal."""
    if collection.get("kind") != "seasonal":
        return True
    start, end = collection.get("seasonal_start"), collection.get("seasonal_end")
    if not start or not end:
        return True
    current = (today.month, today.day)
    first, last = parseDay(start), parseDay(end)
    if first <= last:
        return first <= current <= last
    return current >= first or current <= last


# Reading


def _toDict(row) -> Dict[str, Any]:
    return dict(row) if row is not None else None


async def loadCollection(conn, collectionId: int) -> Optional[Dict[str, Any]]:
    return _toDict(await conn.fetchrow(f"SELECT {_COLUMNS} FROM collections c WHERE c.id = $1", collectionId))


def sortOf(collection: Dict[str, Any]) -> str:
    return collection.get("sort") or DEFAULT_SORTS.get(collection.get("kind") or "manual", "added")


def isRuleBased(collection: Dict[str, Any]) -> bool:
    return collection.get("kind") in RULE_KINDS and bool(collection.get("rules"))


def _manualCondition(collectionId: int):
    def condition(mediaType: str, alias: str, params: List[Any]) -> str:
        params.append(collectionId)
        return (
            f"EXISTS (SELECT 1 FROM collection_items {alias}_ci WHERE {alias}_ci.collection_id = ${len(params)}::int "
            f"AND {alias}_ci.media_type = '{mediaType}' AND {alias}_ci.media_id = {alias}.id)"
        )

    return condition


def _manualPosition(collectionId: int):
    def position(mediaType: str, alias: str, params: List[Any]) -> str:
        params.append(collectionId)
        return (
            f"(SELECT min({alias}_po.sort_order) FROM collection_items {alias}_po "
            f"WHERE {alias}_po.collection_id = ${len(params)}::int AND {alias}_po.media_type = '{mediaType}' "
            f"AND {alias}_po.media_id = {alias}.id)"
        )

    return position


def _ruleCondition(rules: Dict[str, Any], context: RuleContext):
    def condition(mediaType: str, alias: str, params: List[Any]) -> str:
        return compileRules(rules, mediaType, alias, params, context)

    return condition


def itemQuery(collection: Dict[str, Any], viewer: Viewer) -> Dict[str, Any]:
    """The condition, position and order libraryCards reads a collection's items with."""
    sort = sortOf(collection)
    if isRuleBased(collection):
        query = {"condition": _ruleCondition(collection["rules"], viewer.ruleContext), "position": None}
    else:
        query = {"condition": _manualCondition(collection["id"]), "position": _manualPosition(collection["id"])}
    query["order"] = "position" if sort == "manual" and query["position"] else ("added" if sort == "manual" else sort)
    return query


async def collectionCards(
    conn, viewer: Viewer, collection: Dict[str, Any], offset: int = 0, limit: int = 20
) -> Tuple[List[Dict[str, Any]], bool]:
    """One page of the collection's items the viewer may see."""
    query = itemQuery(collection, viewer)
    return await watchCards.libraryCards(
        conn,
        viewer,
        DETAIL_TYPES,
        query["condition"],
        order=query["order"],
        offset=offset,
        limit=limit,
        position=query["position"],
    )


def collectionTypes(collection: Dict[str, Any], storedTypes: Optional[List[str]] = None) -> List[str]:
    """The media types a collection can hold. For manual collections, the types of its items."""
    if isRuleBased(collection):
        return ruleMediaTypes(collection["rules"])
    return [mediaType for mediaType in DETAIL_TYPES if mediaType in (storedTypes or [])]


def canEdit(viewer: Viewer, types: List[str]) -> bool:
    """system.admin, or the manage permission of every media type involved. An empty manual collection needs any one."""
    if "system.admin" in viewer.permissions:
        return True
    if not types:
        return any(f"{scope}.manage" in viewer.permissions for scope in set(SCOPES.values()))
    return all(f"{SCOPES[mediaType]}.manage" in viewer.permissions for mediaType in types)


def summary(collection: Dict[str, Any], itemCount: int, pinned: bool, poster, backdrop, editable: bool) -> Dict:
    return {
        "id": collection["id"],
        "name": collection["name"],
        "description": collection.get("description"),
        "kind": collection.get("kind") or "manual",
        "itemCount": itemCount,
        "pinned": pinned,
        "posterPath": collection.get("poster_path") or poster,
        "backdropPath": collection.get("backdrop_path") or backdrop,
        "isSystem": bool(collection.get("is_system")),
        "sort": sortOf(collection),
        "rules": collection.get("rules"),
        "seasonalStart": collection.get("seasonal_start"),
        "seasonalEnd": collection.get("seasonal_end"),
        "canEdit": editable and not collection.get("is_system"),
    }


async def _visibleStoredSql(conn, viewer: Viewer, params: List[Any]) -> Optional[str]:
    """Stored collection items the viewer may see and that can play, with their artwork."""
    parts = []
    for mediaType in viewer.viewTypes():
        alias = ALIASES[mediaType]
        filterSql, filterParams = await viewer.contentFilter(conn, mediaType, alias, len(params) + 1)
        params.extend(filterParams)
        if mediaType == "album":
            poster = f"COALESCE({alias}.cover_xl, {alias}.cover_big, {alias}.cover_medium, {alias}.cover)"
            backdrop = "NULL::text"
        else:
            poster, backdrop = f"{alias}.poster_path", f"{alias}.backdrop_path"
        parts.append(
            f"SELECT ci.collection_id, ci.sort_order, ci.media_type, ci.media_id, {poster}::text AS poster_path, "
            f"{backdrop}::text AS backdrop_path FROM collection_items ci JOIN {TABLES[mediaType]} {alias} "
            f"ON {alias}.id = ci.media_id WHERE ci.media_type = '{mediaType}' AND ({filterSql}) "
            f"AND {watchCards.hasMediaSql(mediaType, alias)}"
        )
    return " UNION ALL ".join(parts) if parts else None


async def listCollections(conn, viewer: Viewer, includeOutOfSeason: bool = False) -> List[Dict[str, Any]]:
    """
    Every collection the viewer has something to see in, pinned ones first in pin order, then
    by name. Seasonal collections outside their window are left out unless includeOutOfSeason.
    Empty manual collections stay listed for users who may edit them.
    """
    params: List[Any] = [viewer.profileId]
    visible = await _visibleStoredSql(conn, viewer, params)
    if visible is None:
        return []
    rows = await conn.fetch(
        f"""
        WITH visible AS ({visible}),
        counted AS (SELECT collection_id, count(*) AS item_count FROM visible GROUP BY collection_id),
        firsts AS (
            SELECT DISTINCT ON (collection_id) collection_id, poster_path, backdrop_path FROM visible
            WHERE poster_path IS NOT NULL OR backdrop_path IS NOT NULL
            ORDER BY collection_id, sort_order NULLS LAST, media_type, media_id
        ),
        stored AS (
            SELECT collection_id, array_agg(DISTINCT media_type) AS types FROM collection_items GROUP BY collection_id
        )
        SELECT {_COLUMNS}, COALESCE(counted.item_count, 0) AS item_count, firsts.poster_path AS first_poster,
               firsts.backdrop_path AS first_backdrop, stored.types AS stored_types, pin.position AS pin_position
        FROM collections c
        LEFT JOIN counted ON counted.collection_id = c.id
        LEFT JOIN firsts ON firsts.collection_id = c.id
        LEFT JOIN stored ON stored.collection_id = c.id
        LEFT JOIN profile_pinned_collections pin ON pin.collection_id = c.id AND pin.profile_id = $1
        ORDER BY pin.position NULLS LAST, lower(c.name), c.id
        """,
        *params,
    )
    result = []
    for row in rows:
        collection = dict(row)
        if not includeOutOfSeason and not inSeason(collection, viewer.today):
            continue
        types = collectionTypes(collection, row["stored_types"])
        if not set(types) & set(viewer.viewTypes()) and not (collection["kind"] == "manual" and not types):
            continue
        count, poster, backdrop = row["item_count"], row["first_poster"], row["first_backdrop"]
        if isRuleBased(collection) and usesProfile(collection["rules"]):
            count = await watchCards.countItems(
                conn, viewer, DETAIL_TYPES, _ruleCondition(collection["rules"], viewer.ruleContext)
            )
            poster, backdrop = await _artwork(conn, viewer, collection)
        editable = canEdit(viewer, types)
        if count == 0 and not (collection["kind"] == "manual" and editable):
            continue
        result.append(summary(collection, count, row["pin_position"] is not None, poster, backdrop, editable))
    return result


async def _artwork(conn, viewer: Viewer, collection: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """The first poster and the first backdrop among the collection's first items."""
    firstCards, _more = await collectionCards(conn, viewer, collection, 0, ARTWORK_ITEMS)
    poster = next((card["posterPath"] for card in firstCards if card["posterPath"]), None)
    backdrop = next((card["backdropPath"] for card in firstCards if card["backdropPath"]), None)
    return poster, backdrop


async def collectionSummary(conn, viewer: Viewer, collection: Dict[str, Any]) -> Dict[str, Any]:
    """The list entry of one collection, counted live."""
    query = itemQuery(collection, viewer)
    count = await watchCards.countItems(conn, viewer, DETAIL_TYPES, query["condition"])
    poster, backdrop = await _artwork(conn, viewer, collection)
    pinned = await conn.fetchval(
        "SELECT EXISTS(SELECT 1 FROM profile_pinned_collections WHERE profile_id = $1 AND collection_id = $2)",
        viewer.profileId,
        collection["id"],
    )
    storedTypes = await storedTypesOf(conn, collection["id"])
    return summary(
        collection,
        count,
        bool(pinned),
        poster,
        backdrop,
        canEdit(viewer, collectionTypes(collection, storedTypes)),
    )


async def storedTypesOf(conn, collectionId: int) -> List[str]:
    rows = await conn.fetch("SELECT DISTINCT media_type FROM collection_items WHERE collection_id = $1", collectionId)
    return [row["media_type"] for row in rows]


async def pinnedCollections(conn, viewer: Viewer) -> List[Dict[str, Any]]:
    """The profile's pinned collections in pin order, without seasonal ones outside their window."""
    rows = await conn.fetch(
        f"SELECT {_COLUMNS} FROM profile_pinned_collections pin JOIN collections c ON c.id = pin.collection_id "
        "WHERE pin.profile_id = $1 ORDER BY pin.position, c.id",
        viewer.profileId,
    )
    return [dict(row) for row in rows if inSeason(dict(row), viewer.today)]


async def seasonalCollections(conn, viewer: Viewer) -> List[Dict[str, Any]]:
    """Seasonal collections inside their window today, by name."""
    rows = await conn.fetch(f"SELECT {_COLUMNS} FROM collections c WHERE c.kind = 'seasonal' ORDER BY lower(c.name)")
    return [dict(row) for row in rows if inSeason(dict(row), viewer.today)]


async def collectionsOfItem(conn, viewer: Viewer, mediaType: str, mediaId: int) -> List[Dict[str, Any]]:
    """
    The collections an item is stored in, its movie series first and then by name, without
    seasonal ones outside their window.
    """
    rows = await conn.fetch(
        f"SELECT {_COLUMNS} FROM collection_items ci JOIN collections c ON c.id = ci.collection_id "
        "WHERE ci.media_type = $1 AND ci.media_id = $2 "
        "ORDER BY (c.kind = 'franchise') DESC, lower(c.name), c.id",
        mediaType,
        mediaId,
    )
    return [{"id": row["id"], "name": row["name"]} for row in rows if inSeason(dict(row), viewer.today)]


# Stored matches


async def refreshItems(conn, collection: Dict[str, Any], context: RuleContext) -> int:
    """
    Store the items a rule based collection matches, in its sort order, and return how many.
    Rules that read a profile's progress store nothing. Manual collections are left as they are.
    """
    if not isRuleBased(collection):
        return 0
    if usesProfile(collection["rules"]):
        async with conn.transaction():
            await conn.execute("DELETE FROM collection_items WHERE collection_id = $1", collection["id"])
            await conn.execute(
                "UPDATE collections SET items_refreshed_at = $2 WHERE id = $1", collection["id"], context.now
            )
        return 0
    systemContext = RuleContext(now=context.now, profileId=None, region=context.region)
    sort = sortOf(collection)
    order = ORDERS["added" if sort == "manual" else sort]
    union, params = await itemsUnion(
        conn,
        None,
        DETAIL_TYPES,
        _ruleCondition(collection["rules"], systemContext),
        withAdded=sort in ("added", "manual"),
        requireMedia=False,
    )
    async with conn.transaction():
        await conn.execute("DELETE FROM collection_items WHERE collection_id = $1", collection["id"])
        stored = 0
        if union is not None:
            params.append(collection["id"])
            status = await conn.execute(
                f"""
                INSERT INTO collection_items (collection_id, media_type, media_id, sort_order)
                SELECT ${len(params)}::int, media_type, id, row_number() OVER (ORDER BY {order})
                FROM ({union}) items
                """,
                *params,
            )
            stored = int(status.split()[-1])
        await conn.execute(
            "UPDATE collections SET items_refreshed_at = $2 WHERE id = $1", collection["id"], context.now
        )
    return stored


# Changes


def _cleanName(name: Any) -> str:
    if not isinstance(name, str) or not name.strip():
        raise CollectionError("A collection needs a name.")
    if len(name.strip()) > NAME_MAX_LENGTH:
        raise CollectionError(f"A collection name has at most {NAME_MAX_LENGTH} characters.")
    return name.strip()


def normalizeChange(values: Dict[str, Any], existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    The collection columns a create or update writes, checked against each other. values holds
    the request's fields in camelCase, existing the stored collection for an update.
    """
    current = existing or {}
    kind = values.get("kind", current.get("kind") or "manual")
    if kind not in KINDS:
        raise CollectionError(f"A collection kind is one of {', '.join(KINDS)}.")
    columns: Dict[str, Any] = {"kind": kind}
    if "name" in values or existing is None:
        columns["name"] = _cleanName(values.get("name"))
    if "description" in values:
        description = values.get("description")
        columns["description"] = description.strip() if isinstance(description, str) and description.strip() else None
    rules = values["rules"] if "rules" in values else current.get("rules")
    if kind in RULE_KINDS:
        if rules is None:
            raise CollectionError("A smart, franchise or seasonal collection needs rules.")
        try:
            columns["rules"] = validateRules(rules)
        except ValueError as error:
            raise CollectionError(str(error))
    else:
        if values.get("rules") is not None:
            raise CollectionError("A manual collection holds picked items and takes no rules.")
        columns["rules"] = None
    if kind == "seasonal":
        start = values.get("seasonalStart", current.get("seasonal_start"))
        end = values.get("seasonalEnd", current.get("seasonal_end"))
        if not start or not end:
            raise CollectionError("A seasonal collection needs a first and a last day.")
        parseDay(start)
        parseDay(end)
        columns["seasonal_start"], columns["seasonal_end"] = start, end
    else:
        columns["seasonal_start"] = columns["seasonal_end"] = None
    if "sort" in values:
        sort = values.get("sort")
        if sort is not None and sort not in watchCards.SORTS:
            raise CollectionError(f"A collection sorts by one of {', '.join(watchCards.SORTS)}.")
        columns["sort"] = sort
    if values.get("items") is not None and kind != "manual":
        raise CollectionError("Only manual collections take picked items.")
    return columns


async def checkItems(conn, items: List[Dict[str, Any]]) -> List[Tuple[str, int]]:
    """The picked items as (mediaType, id) in order, without repeats. Raises when one does not exist."""
    refs: List[Tuple[str, int]] = []
    for item in items:
        mediaType, mediaId = item.get("mediaType"), item.get("id")
        if mediaType not in DETAIL_TYPES or not isinstance(mediaId, int) or isinstance(mediaId, bool):
            raise CollectionError("Each item names a mediaType of movie, show, anime or album and an id.")
        if (mediaType, mediaId) not in refs:
            refs.append((mediaType, mediaId))
    if len(refs) > MAX_MANUAL_ITEMS:
        raise CollectionError(f"A collection holds at most {MAX_MANUAL_ITEMS} items.")
    for mediaType in DETAIL_TYPES:
        ids = [mediaId for itemType, mediaId in refs if itemType == mediaType]
        if not ids:
            continue
        found = {
            row["id"] for row in await conn.fetch(f"SELECT id FROM {TABLES[mediaType]} WHERE id = ANY($1::int[])", ids)
        }
        missing = [mediaId for mediaId in ids if mediaId not in found]
        if missing:
            raise CollectionError(f"No {mediaType} with id {missing[0]} is in the library.", status=404)
    return refs


async def replaceItems(conn, collectionId: int, refs: List[Tuple[str, int]]) -> None:
    await conn.execute("DELETE FROM collection_items WHERE collection_id = $1", collectionId)
    if refs:
        await conn.execute(
            """
            INSERT INTO collection_items (collection_id, media_type, media_id, sort_order)
            SELECT $1, i.media_type, i.media_id, i.position
            FROM unnest($2::text[], $3::int[]) WITH ORDINALITY AS i(media_type, media_id, position)
            """,
            collectionId,
            [mediaType for mediaType, _ in refs],
            [mediaId for _, mediaId in refs],
        )


async def addItem(conn, collectionId: int, mediaType: str, mediaId: int) -> bool:
    """Put one item at the end of a manual collection. False when it was already in it."""
    count = await conn.fetchval("SELECT count(*) FROM collection_items WHERE collection_id = $1", collectionId)
    if count >= MAX_MANUAL_ITEMS:
        raise CollectionError(f"A collection holds at most {MAX_MANUAL_ITEMS} items.")
    added = await conn.fetchval(
        """
        INSERT INTO collection_items (collection_id, media_type, media_id, sort_order)
        SELECT $1, $2, $3, COALESCE(MAX(sort_order), 0) + 1 FROM collection_items WHERE collection_id = $1
        ON CONFLICT DO NOTHING RETURNING 1
        """,
        collectionId,
        mediaType,
        mediaId,
    )
    if added:
        await conn.execute("UPDATE collections SET updated_at = now() WHERE id = $1", collectionId)
    return bool(added)


async def removeItem(conn, collectionId: int, mediaType: str, mediaId: int) -> bool:
    """Take one item out of a manual collection. False when it was not in it."""
    removed = await conn.fetchval(
        "DELETE FROM collection_items WHERE collection_id = $1 AND media_type = $2 AND media_id = $3 RETURNING 1",
        collectionId,
        mediaType,
        mediaId,
    )
    if removed:
        await conn.execute("UPDATE collections SET updated_at = now() WHERE id = $1", collectionId)
    return bool(removed)


async def writeCollection(
    conn,
    columns: Dict[str, Any],
    refs: Optional[List[Tuple[str, int]]],
    context: RuleContext,
    collectionId: Optional[int] = None,
) -> Dict[str, Any]:
    """Insert or update a collection, its picked items and its stored matches, and return it."""
    try:
        async with conn.transaction():
            if collectionId is None:
                names = list(columns)
                placeholders = ", ".join(f"${index + 1}" for index in range(len(names)))
                collectionId = await conn.fetchval(
                    f"INSERT INTO collections ({', '.join(names)}) VALUES ({placeholders}) RETURNING id",
                    *columns.values(),
                )
            else:
                assignments = ", ".join(f"{name} = ${index + 2}" for index, name in enumerate(columns))
                await conn.execute(
                    f"UPDATE collections SET {assignments}, updated_at = now() WHERE id = $1",
                    collectionId,
                    *columns.values(),
                )
            if refs is not None:
                await replaceItems(conn, collectionId, refs)
    except asyncpg.UniqueViolationError:
        raise CollectionError("A collection with that name already exists.", status=409)
    collection = await loadCollection(conn, collectionId)
    if isRuleBased(collection):
        await refreshItems(conn, collection, context)
    return collection


async def pin(conn, profileId: int, collectionId: int) -> None:
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('watch-pins'), $1)", profileId)
        if await conn.fetchval(
            "SELECT EXISTS(SELECT 1 FROM profile_pinned_collections WHERE profile_id = $1 AND collection_id = $2)",
            profileId,
            collectionId,
        ):
            return
        count = await conn.fetchval("SELECT count(*) FROM profile_pinned_collections WHERE profile_id = $1", profileId)
        if count >= MAX_PINNED:
            raise CollectionError(f"A profile pins at most {MAX_PINNED} collections.")
        await conn.execute(
            """
            INSERT INTO profile_pinned_collections (profile_id, collection_id, position)
            SELECT $1, $2, COALESCE(max(position) + 1, 0) FROM profile_pinned_collections WHERE profile_id = $1
            """,
            profileId,
            collectionId,
        )


async def unpin(conn, profileId: int, collectionId: int) -> None:
    await conn.execute(
        "DELETE FROM profile_pinned_collections WHERE profile_id = $1 AND collection_id = $2", profileId, collectionId
    )


# Editor support

# Cards a rule preview returns at most.
PREVIEW_ITEMS = 24
# Values a suggestion list returns at most.
SUGGESTION_LIMIT = 200
# Rule fields with value suggestions and the column holding them. Entries are names or objects with a name.
SUGGESTION_COLUMNS = {"keyword": "keywords", "studio": "studios", "director": "directors"}
_SUGGESTION_VALUES = (
    "SELECT CASE WHEN jsonb_typeof(entry) = 'object' THEN entry->>'name' ELSE entry #>> '{{}}' END "
    "FROM jsonb_array_elements(CASE WHEN jsonb_typeof({column}) = 'array' THEN {column} ELSE '[]'::jsonb END) entry"
)


async def previewRules(
    conn, viewer: Viewer, rawRules: Any, sort: Optional[str] = None, limit: int = PREVIEW_ITEMS
) -> Dict[str, Any]:
    """The first cards and the count of what a rule set matches for the viewer, before it is saved."""
    try:
        rules = validateRules(rawRules)
    except ValueError as error:
        raise CollectionError(str(error), status=422)
    order = sort if sort in watchCards.SORTS and sort != "manual" else DEFAULT_SORTS["smart"]
    condition = _ruleCondition(rules, viewer.ruleContext)
    items, more = await watchCards.libraryCards(conn, viewer, DETAIL_TYPES, condition, order=order, limit=limit)
    count = await watchCards.countItems(conn, viewer, DETAIL_TYPES, condition)
    return {"items": items, "count": count, "more": more}


async def ruleValueSuggestions(conn, viewer: Viewer, fieldName: str) -> List[Dict[str, Any]]:
    """Names stored for a keyword, studio or director rule across the libraries the viewer sees, most used first."""
    column = SUGGESTION_COLUMNS.get(fieldName)
    if column is None:
        raise CollectionError(f"Suggestions exist for {', '.join(SUGGESTION_COLUMNS)}.", status=422)
    params: List[Any] = []
    parts = []
    for mediaType in VIDEO_TYPES:
        if not viewer.canView(mediaType):
            continue
        alias = ALIASES[mediaType]
        filterSql, filterParams = await viewer.contentFilter(conn, mediaType, alias, len(params) + 1)
        params.extend(filterParams)
        values = _SUGGESTION_VALUES.format(column=f"{alias}.{column}")
        parts.append(
            f"SELECT name FROM {TABLES[mediaType]} {alias} CROSS JOIN LATERAL ({values}) found(name) "
            f"WHERE {filterSql}"
        )
    if not parts:
        return []
    rows = await conn.fetch(
        f"SELECT min(name) AS name, count(*) AS count FROM ({' UNION ALL '.join(parts)}) named "
        f"WHERE name IS NOT NULL AND btrim(name) <> '' GROUP BY lower(name) "
        f"ORDER BY count(*) DESC, min(name) LIMIT {SUGGESTION_LIMIT}",
        *params,
    )
    return [{"name": row["name"], "count": row["count"]} for row in rows]


# System collections


async def _ruleMatchesAny(conn, rules: Dict[str, Any], context: RuleContext) -> bool:
    """Whether the rules match at least one item with a file. Stops at the first match."""
    union, params = await itemsUnion(conn, None, DETAIL_TYPES, _ruleCondition(rules, context))
    if union is None:
        return False
    return bool(await conn.fetchval(f"SELECT EXISTS (SELECT 1 FROM ({union}) items)", *params))


async def desiredSystemCollections(conn, context: RuleContext) -> Dict[str, Dict[str, Any]]:
    """The system collections the library qualifies for now, keyed by system key."""
    desired: Dict[str, Dict[str, Any]] = {}
    franchises = await conn.fetch(
        """
        SELECT collection_id,
               (array_agg(collection_name ORDER BY release_date NULLS LAST, id)
                    FILTER (WHERE collection_name IS NOT NULL AND collection_name <> ''))[1] AS name
        FROM movies WHERE collection_id IS NOT NULL AND has_file
        GROUP BY collection_id HAVING count(*) >= $1
        """,
        FRANCHISE_MIN_MOVIES,
    )
    for row in franchises:
        desired[f"{FRANCHISE_PREFIX}{row['collection_id']}"] = {
            "name": row["name"] or f"Collection {row['collection_id']}",
            "description": None,
            "kind": "franchise",
            "sort": "year",
            "tmdb_collection_id": row["collection_id"],
            "rules": {
                "match": "all",
                "conditions": [{"field": "tmdbCollection", "op": "is", "value": row["collection_id"]}],
            },
        }
    for spec in SYSTEM_RULE_COLLECTIONS:
        rules = validateRules(spec["rules"])
        if await _ruleMatchesAny(conn, rules, context):
            desired[spec["key"]] = {
                "name": spec["name"],
                "description": spec["description"],
                "kind": spec["kind"],
                "sort": spec["sort"],
                "seasonal_start": spec.get("seasonalStart"),
                "seasonal_end": spec.get("seasonalEnd"),
                "rules": rules,
            }
    decadeParts = [
        f"SELECT ({yearSql(mediaType, ALIASES[mediaType])} / 10) * 10 AS decade FROM {TABLES[mediaType]} "
        f"{ALIASES[mediaType]} WHERE {watchCards.hasMediaSql(mediaType, ALIASES[mediaType])}"
        for mediaType in VIDEO_TYPES
    ]
    decades = await conn.fetch(
        f"SELECT decade, count(*) AS items FROM ({' UNION ALL '.join(decadeParts)}) years "
        "WHERE decade IS NOT NULL GROUP BY decade HAVING count(*) >= $1 ORDER BY decade",
        DECADE_MIN_ITEMS,
    )
    for row in decades:
        decade = int(row["decade"])
        desired[f"{DECADE_PREFIX}{decade}"] = {
            "name": f"{decade}s",
            "description": f"Movies and series from {decade} to {decade + 9}.",
            "kind": "smart",
            "sort": "rating",
            "rules": {
                "match": "all",
                "conditions": [
                    {"field": "decade", "op": "is", "value": decade},
                    {"field": "mediaType", "op": "is", "value": list(VIDEO_TYPES)},
                ],
            },
        }
    return desired


async def maintainSystemCollections(conn, now: datetime) -> Dict[str, int]:
    """
    Create, update and remove the system collections, then store the matches of every rule
    based collection. A system collection whose name a user collection already holds is skipped.
    Returns counts of what changed.

    The work runs in one transaction holding a transaction advisory lock, so a second run at the
    same time skips. A session lock would be taken and released on different server connections
    behind PgBouncer's transaction pooling and could stay held. Each change runs in a savepoint,
    so a skipped name leaves the rest in place.
    """
    context = RuleContext(
        now=now,
        profileId=None,
        region=await profiles.releaseRegion(conn),
    )
    counts = {"created": 0, "updated": 0, "removed": 0, "skipped": 0, "refreshed": 0}
    async with conn.transaction():
        if not await conn.fetchval("SELECT pg_try_advisory_xact_lock(hashtext('watch-collections'))"):
            return counts
        await _maintainLocked(conn, context, counts)
    return counts


async def _maintainLocked(conn, context: RuleContext, counts: Dict[str, int]) -> None:
    """The body of maintainSystemCollections, run while its lock is held."""
    desired = await desiredSystemCollections(conn, context)
    existing = {
        row["system_key"]: dict(row)
        for row in await conn.fetch(
            f"SELECT {_COLUMNS} FROM collections c WHERE c.is_system AND c.system_key IS NOT NULL"
        )
    }
    for key, spec in desired.items():
        values = {
            "name": spec["name"],
            "description": spec.get("description"),
            "kind": spec["kind"],
            "sort": spec.get("sort"),
            "rules": spec["rules"],
            "seasonal_start": spec.get("seasonal_start"),
            "seasonal_end": spec.get("seasonal_end"),
            "tmdb_collection_id": spec.get("tmdb_collection_id"),
        }
        try:
            async with conn.transaction():
                if key in existing:
                    current = existing[key]
                    if any(current.get(name) != value for name, value in values.items()):
                        assignments = ", ".join(f"{name} = ${index + 2}" for index, name in enumerate(values))
                        await conn.execute(
                            f"UPDATE collections SET {assignments}, updated_at = now() WHERE id = $1",
                            current["id"],
                            *values.values(),
                        )
                        counts["updated"] += 1
                else:
                    names = [*values, "is_system", "system_key"]
                    placeholders = ", ".join(f"${index + 1}" for index in range(len(names)))
                    await conn.execute(
                        f"INSERT INTO collections ({', '.join(names)}) VALUES ({placeholders})",
                        *values.values(),
                        True,
                        key,
                    )
                    counts["created"] += 1
        except asyncpg.UniqueViolationError:
            logger.info("Skipped the system collection %s because a collection named %s exists.", key, spec["name"])
            counts["skipped"] += 1
    stale = [current["id"] for key, current in existing.items() if key not in desired]
    if stale:
        await conn.execute("DELETE FROM collections WHERE id = ANY($1::int[])", stale)
        counts["removed"] = len(stale)
    ruleBased = await conn.fetch(
        f"SELECT {_COLUMNS} FROM collections c WHERE c.kind <> 'manual' AND c.rules IS NOT NULL ORDER BY c.id"
    )
    for row in ruleBased:
        await refreshItems(conn, dict(row), context)
        counts["refreshed"] += 1
