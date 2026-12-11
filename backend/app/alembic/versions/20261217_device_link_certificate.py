"""device link certificate

Revision ID: device_link_certificate
Revises: episode_sync
Create Date: 2026-12-17

device_links.tls_root_sha256 holds the SHA-256 fingerprint of the root certificate a TV saw when
it started a link over a local network address. Approval and pickup are refused when it differs
from the server's own root certificate, which means something between the TV and the server
answered with another certificate. Null for a link started over the public address or from a
browser.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "device_link_certificate"
down_revision: Union[str, None] = "episode_sync"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("device_links", sa.Column("tls_root_sha256", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("device_links", "tls_root_sha256")
