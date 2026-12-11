"""hardware driver length

Revision ID: hardware_driver_length
Revises: party_activity_rules
Create Date: 2026-12-20

driver_version holds the full driver line vainfo reports, which runs past fifty characters for
Intel's media driver. A longer line failed the insert and left the GPU out of the device list.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "hardware_driver_length"
down_revision: Union[str, None] = "party_activity_rules"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("hardware_accel_devices", "driver_version", type_=sa.String(255), existing_nullable=True)


def downgrade() -> None:
    op.execute("UPDATE hardware_accel_devices SET driver_version = LEFT(driver_version, 50)")
    op.alter_column("hardware_accel_devices", "driver_version", type_=sa.String(50), existing_nullable=True)
