"""The realtime delivery reads the permissions of several accounts in one query, the same as one by one."""

from app.core import webtransport
from app.core.permissions import getUserPermissions


async def test_batch_permissions_match_the_single_read(pool):
    groupId = await pool.fetchval(
        "INSERT INTO permission_groups (name, display_name, is_system, priority) "
        "VALUES ('rtbatch-watchers', 'Realtime batch', FALSE, 1) RETURNING id"
    )
    await pool.execute(
        "INSERT INTO permission_group_permissions (group_id, permission_name) VALUES ($1, 'movies.view'), "
        "($1, 'system.downloads')",
        groupId,
    )
    activeId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('rtbatch-active', NULL, TRUE) RETURNING id"
    )
    bareId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('rtbatch-bare', NULL, TRUE) RETURNING id"
    )
    disabledId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('rtbatch-off', NULL, FALSE) RETURNING id"
    )
    await pool.execute(
        "INSERT INTO user_groups (user_id, group_id) VALUES ($1, $3), ($2, $3)", activeId, disabledId, groupId
    )
    missingId = activeId + 100000
    try:
        found = await webtransport.accountPermissionsMany([activeId, bareId, disabledId, missingId])
        async with pool.acquire() as conn:
            assert found[activeId] == await getUserPermissions(conn, activeId)
        assert {"movies.view", "system.downloads"} <= found[activeId]
        assert found[bareId] == set()
        assert found[disabledId] is None and found[missingId] is None
        assert await webtransport.accountPermissions(activeId) == found[activeId]
        assert await webtransport.accountPermissionsMany([]) == {}
    finally:
        await pool.execute("DELETE FROM users WHERE id = ANY($1::int[])", [activeId, bareId, disabledId])
        await pool.execute("DELETE FROM permission_groups WHERE id = $1", groupId)
