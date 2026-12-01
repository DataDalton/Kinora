"""stored OIDC provider configs are encrypted

Revision ID: oidc_configs_encrypted
Revises: seed_limits_managed
Create Date: 2026-11-30

OIDC provider configs were once stored as plain JSON while flagged as encrypted. Every
provider config row whose value is not a token for the current SECRET_KEY and parses as a
JSON object is encrypted in place with the same cipher the app reads it with.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from cryptography.fernet import InvalidToken

from app.core.security import decrypt_value, encrypt_value

revision: str = "oidc_configs_encrypted"
down_revision: Union[str, None] = "seed_limits_managed"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def isPlainConfig(value: str) -> bool:
    """True when the value is a readable JSON object and not a token of the current cipher."""
    try:
        decrypt_value(value)
        return False
    except InvalidToken, ValueError, TypeError:
        pass
    try:
        return isinstance(json.loads(value), dict)
    except json.JSONDecodeError:
        return False


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT key, value FROM app_settings "
            "WHERE category = 'oidc_provider' AND key ~ '^oidc_provider_[0-9]+_config$' AND value IS NOT NULL"
        )
    ).fetchall()
    for key, value in rows:
        if not isPlainConfig(value):
            continue
        conn.execute(
            sa.text(
                "UPDATE app_settings SET value = :value, is_encrypted = TRUE, updated_at = NOW() WHERE key = :key"
            ),
            {"key": key, "value": encrypt_value(value)},
        )


def downgrade() -> None:
    pass
