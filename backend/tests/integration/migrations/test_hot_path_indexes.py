"""The hot_path_indexes migration adds its indexes, the queries they serve can use them, and the downgrade removes them."""

import importlib.util
from pathlib import Path

import app.alembic
from app.services.media_analysis import store
from tests.integration.conftest import runAlembic

PREVIOUS = "player_settings"
REVISION = "hot_path_indexes"


def migration():
    path = Path(app.alembic.__path__[0]) / "versions" / "20261225_hot_path_indexes.py"
    spec = importlib.util.spec_from_file_location("hotPathIndexes", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


INDEX_NAMES = {name for name, _target, _covered in migration().INDEXES}


def test_the_indexes_come_and_go(scratchDatabase):
    import psycopg

    from tests.conftest import testDatabaseUrl

    name = scratchDatabase("hot_path")

    def present():
        with psycopg.connect(testDatabaseUrl(name)) as conn:
            rows = conn.execute("SELECT indexname FROM pg_indexes WHERE indexname = ANY(%s)", (list(INDEX_NAMES),))
            return {row[0] for row in rows}

    runAlembic(name, "upgrade", REVISION)
    assert present() == INDEX_NAMES
    runAlembic(name, "downgrade", PREVIOUS)
    assert present() == set()
    runAlembic(name, "upgrade", REVISION)
    assert present() == INDEX_NAMES


async def planOf(conn, query, *params, ordered=False) -> str:
    """
    The plan of a query when whole table reads are the last resort, as they are on a large table.
    ordered also keeps it from collecting rows out of their index order, which small tables favor.
    """
    async with conn.transaction():
        await conn.execute("SET LOCAL enable_seqscan = off")
        if ordered:
            await conn.execute("SET LOCAL enable_bitmapscan = off")
        return "\n".join(row[0] for row in await conn.fetch(f"EXPLAIN {query}", *params))


async def test_each_query_can_use_its_index(conn):
    for table, column in (("movies", "original_title"), ("shows", "original_title"), ("anime", "original_title")):
        plan = await planOf(conn, f"SELECT id FROM {table} WHERE title ILIKE '%abcd%' OR {column} ILIKE '%abcd%'")
        assert f"idx_{table}_original_title_trgm" in plan and f"idx_{table}_title_trgm" in plan
    plan = await planOf(conn, "SELECT id FROM albums WHERE title ILIKE '%abcd%' OR artist_name ILIKE '%abcd%'")
    assert "idx_albums_artist_name_trgm" in plan
    for table in ("episodes", "anime_episodes"):
        assert f"idx_{table}_file_path" in await planOf(conn, f"SELECT id FROM {table} WHERE file_path = $1", "/a")
    plan = await planOf(
        conn,
        "SELECT * FROM playback_history WHERE ended_at IS NOT NULL ORDER BY ended_at DESC, id DESC LIMIT 20",
        ordered=True,
    )
    assert "idx_playback_history_ended" in plan and "Sort" not in plan
    plan = await planOf(conn, f"SELECT count(*) {store._ANALYSIS_DUE}", store.ANALYSIS_VERSION, 1.0)
    assert "idx_media_files_video" in plan
