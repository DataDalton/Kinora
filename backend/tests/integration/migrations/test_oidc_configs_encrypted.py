"""The oidc_configs_encrypted migration encrypts provider configs stored as plain JSON."""

import json

import psycopg
import pytest

from app.core.config import settings
from app.core.security import decrypt_value, encrypt_value
from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "seed_limits_managed"
HEAD = "oidc_configs_encrypted"

PLAIN_CONFIG = {"id": 1, "name": "Plain", "provider_url": "https://plain.test", "client_secret": "s1"}
ENCRYPTED_CONFIG = {"id": 2, "name": "Sealed", "provider_url": "https://sealed.test", "client_secret": "s2"}
ENCRYPTED_VALUE = encrypt_value(json.dumps(ENCRYPTED_CONFIG))


def storedValue(database, key):
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        return conn.execute("SELECT value, is_encrypted FROM app_settings WHERE key = %s", (key,)).fetchone()


@pytest.fixture(scope="module")
def database():
    # The alembic subprocess reads SECRET_KEY from the environment. The test session sets its own on settings.
    patch = pytest.MonkeyPatch()
    patch.setenv("SECRET_KEY", settings.SECRET_KEY)
    name = f"{TEST_DATABASE}_oidc_encrypted"
    dropDatabase(name)
    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    try:
        runAlembic(name, "upgrade", PREVIOUS)
        with psycopg.connect(testDatabaseUrl(name), autocommit=True) as conn:
            rows = [
                ("oidc_provider_1_config", json.dumps(PLAIN_CONFIG), "oidc_provider"),
                ("oidc_provider_2_config", ENCRYPTED_VALUE, "oidc_provider"),
                ("oidc_state_abc", json.dumps({"provider_id": 1}), "oidc_state"),
            ]
            for key, value, category in rows:
                conn.execute(
                    "INSERT INTO app_settings (key, value, value_type, is_encrypted, category) "
                    "VALUES (%s, %s, 'json', TRUE, %s)",
                    (key, value, category),
                )
        runAlembic(name, "upgrade", HEAD)
        yield name
    finally:
        dropDatabase(name)
        patch.undo()


def test_plain_config_is_encrypted(database):
    value, isEncrypted = storedValue(database, "oidc_provider_1_config")
    assert isEncrypted
    assert json.loads(decrypt_value(value)) == PLAIN_CONFIG


def test_encrypted_config_is_left_alone(database):
    value, isEncrypted = storedValue(database, "oidc_provider_2_config")
    assert isEncrypted
    assert value == ENCRYPTED_VALUE


def test_other_categories_are_left_alone(database):
    value, _ = storedValue(database, "oidc_state_abc")
    assert json.loads(value) == {"provider_id": 1}
