"""The mesh health view: members with link state, latency and fairness, record counts and meshes."""

from app.services.mesh import health
from tests.integration.mesh.serveSupport import meshWorld  # noqa: F401


async def test_health_view(meshWorld):
    conn, owner, bravo, echo, m1 = meshWorld.conn, meshWorld.owner, meshWorld.bravo, meshWorld.echo, meshWorld.m1
    await conn.execute(
        "INSERT INTO mesh_link_state (mesh_id, public_key, rtt_ms, outbound, connected_at) "
        "VALUES ($1, $2, 12.5, TRUE, NOW())",
        m1,
        bravo.publicKey,
    )
    await conn.execute("UPDATE mesh_members SET last_seen_at = NOW() WHERE public_key = $1", bravo.publicKey)
    await conn.execute(
        "INSERT INTO mesh_member_speed (public_key, ping_ms, ping_at, probe_bps) VALUES ($1, 40, NOW(), 1000) "
        "ON CONFLICT (public_key) DO UPDATE SET ping_ms = 40, probe_bps = 1000",
        echo.publicKey,
    )
    await conn.execute(
        "INSERT INTO mesh_fairness (public_key, day, up_bytes, down_bytes) VALUES ($1, CURRENT_DATE, 100, 700) "
        "ON CONFLICT (public_key, day) DO UPDATE SET up_bytes = 100, down_bytes = 700",
        bravo.publicKey,
    )
    view = await health.healthView(conn, owner.publicKey)
    members = {m["public_key"]: m for m in view["members"]}
    assert owner.publicKey not in members and bravo.publicKey in members and echo.publicKey in members
    b, e = members[bravo.publicKey], members[echo.publicKey]
    assert b["connected"] and b["online"] and b["latency_ms"] == 12.5 and b["latency_source"] == "link"
    assert not e["connected"] and e["latency_ms"] == 40 and e["latency_source"] == "ping" and e["probe_bps"] == 1000
    assert (b["uploaded"], b["downloaded"], b["balance"]) == (100, 700, 600)
    assert view["members"][0]["public_key"] == bravo.publicKey, "connected members come first"
    kinds = {r["kind"]: r for r in view["records"]}
    assert kinds["member.add"]["records"] >= 3 and kinds["member.add"]["own"] >= 1
    assert view["coordinates"] == {"self": None, "global": []}, "empty until measured"
    assert b["coordinates"] is None and b["estimated_ms"] is None
    meshes = {m["id"]: m for m in view["meshes"]}
    assert meshes[m1]["connected"] == 1 and meshes[m1]["members"] >= 3

    await conn.execute("UPDATE mesh_link_state SET updated_at = NOW() - INTERVAL '10 minutes'")
    stale = {m["public_key"]: m for m in (await health.healthView(conn, owner.publicKey))["members"]}
    assert not stale[bravo.publicKey]["connected"], "a link the node stopped reporting no longer counts"
