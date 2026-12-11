"""cast devices

Revision ID: cast_devices
Revises: device_links
Create Date: 2026-12-03

Play on another device keeps no table. Device presence, playback state and commands live in
Dragonfly under kinora:remote keys with a short expiry, and a device disappears when its
realtime socket closes, its sign-in session is revoked or its heartbeat stops. Nothing about
a device outlives the tab that registered it, so there is nothing to store in Postgres. The
revision exists so the migration chain keeps its fixed order.
"""

from typing import Sequence, Union

revision: str = "cast_devices"
down_revision: Union[str, None] = "device_links"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
