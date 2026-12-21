"""Fixtures for the mesh tests that run against the session database."""

import pytest

from tests.helpers.mesh import makeIdentity


class Rollback(Exception):
    """Raised inside txConn to end its transaction without committing."""


@pytest.fixture
async def txConn(pool):
    """A connection inside a transaction that is rolled back after the test, so nothing it writes stays."""
    async with pool.acquire() as connection:
        transaction = connection.transaction()
        await transaction.start()
        try:
            yield connection
        finally:
            await transaction.rollback()


@pytest.fixture
def allowPrivateAddresses(monkeypatch):
    """Lets members use loopback and LAN addresses, since every test instance runs on one machine."""
    from app.services.mesh import addresses

    monkeypatch.setattr(addresses, "allowPrivate", True)


@pytest.fixture
def selfIdentity(monkeypatch):
    """This instance's mesh identity, generated in memory and returned by every loadIdentity the API calls."""
    import app.api.v1.endpoints.mesh as meshApi
    from app.services.mesh import identity

    me = makeIdentity("Self")

    async def loadMe(create=True, conn=None):
        return me

    monkeypatch.setattr(meshApi, "loadIdentity", loadMe)
    monkeypatch.setattr(identity, "loadIdentity", loadMe)
    return me
