"""
Genre filters and genre lists of the library pages.

Genres are stored as JSONB arrays in two shapes, plain names for movies and shows and
{"name": ...} objects for anime and albums (Deezer adds an id). Every helper here reads both,
and matches names without regard to case.
"""

from typing import Any, Dict, List, Optional

# Most genre values one list request may filter by.
MAX_GENRE_FILTERS = 10
# Longest genre name a filter accepts.
MAX_GENRE_LENGTH = 100


def genreElements(column: str) -> str:
    """SQL set of the elements of a genres column, empty when the column holds no array."""
    return f"jsonb_array_elements(CASE WHEN jsonb_typeof({column}) = 'array' THEN {column} ELSE '[]'::jsonb END)"


def genreName(element: str) -> str:
    """SQL text of one genre element, the name of an object or the string itself."""
    return f"COALESCE({element} ->> 'name', {element} #>> '{{}}')"


def genreMatch(column: str, placeholder: str) -> str:
    """SQL condition that the genres column holds the genre bound to placeholder."""
    return f"EXISTS (SELECT 1 FROM {genreElements(column)} g WHERE lower({genreName('g')}) = lower({placeholder}))"


def cleanGenres(genres: Optional[List[str]]) -> List[str]:
    """The distinct non-empty genre values of a request, trimmed and capped."""
    cleaned: List[str] = []
    seen = set()
    for value in genres or []:
        if not isinstance(value, str):
            continue
        name = value.strip()[:MAX_GENRE_LENGTH]
        if name and name.lower() not in seen:
            seen.add(name.lower())
            cleaned.append(name)
        if len(cleaned) >= MAX_GENRE_FILTERS:
            break
    return cleaned


def addGenreConditions(
    conditions: List[str], params: List[Any], column: str, genres: Optional[List[str]], extra: Optional[str] = None
) -> None:
    """
    Append one condition per requested genre, all of which must match, and bind each value.
    extra is SQL that also satisfies a genre, such as a match on an artist's albums, with the
    text {placeholder} where the genre's parameter goes.
    """
    for name in cleanGenres(genres):
        params.append(name)
        placeholder = f"${len(params)}"
        condition = genreMatch(column, placeholder)
        if extra:
            condition = f"({condition} OR {extra.replace("{placeholder}", placeholder)})"
        conditions.append(condition)


def genreNamesOf(value: Any) -> List[str]:
    """Genre names of one stored genres value, in their order."""
    names = []
    for entry in value or [] if isinstance(value, list) else []:
        name = entry.get("name") if isinstance(entry, dict) else entry
        if isinstance(name, str) and name.strip() and name.strip() not in names:
            names.append(name.strip())
    return names


async def libraryGenres(conn, tables: List[str]) -> List[Dict[str, Any]]:
    """
    Every genre in the given tables with how many items carry it, sorted by name. Names that
    differ only in case are counted together under their most common spelling.
    """
    parts = [
        f"SELECT '{table}' AS source, x.id, {genreName('g')} AS name FROM {table} x "
        f"CROSS JOIN LATERAL {genreElements('x.genres')} g"
        for table in tables
    ]
    rows = await conn.fetch(f"""
        WITH names AS ({' UNION '.join(parts)}),
        counted AS (
            SELECT lower(name) AS folded, name, count(*) AS uses FROM names
            WHERE name IS NOT NULL AND name <> '' GROUP BY lower(name), name
        )
        SELECT DISTINCT ON (folded) name, sum(uses) OVER (PARTITION BY folded) AS count
        FROM counted ORDER BY folded, uses DESC, name
        """)
    return [{"name": row["name"], "count": int(row["count"])} for row in rows]
