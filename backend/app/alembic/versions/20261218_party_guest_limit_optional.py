"""party guest limit optional

Revision ID: party_guest_limit_optional
Revises: device_link_certificate
Create Date: 2026-12-18

watch_parties.max_guests becomes nullable with no default. Null means the party takes any number
of guests, which is what a new party gets unless the host picks a limit. The check that a limit
lies between 0 and 50 stays, and a null passes it. Parties that exist keep their limit.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "party_guest_limit_optional"
down_revision: Union[str, None] = "device_link_certificate"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("watch_parties", "max_guests", existing_type=sa.Integer(), nullable=True, server_default=None)


def downgrade() -> None:
    op.execute("UPDATE watch_parties SET max_guests = 50 WHERE max_guests IS NULL")
    op.alter_column("watch_parties", "max_guests", existing_type=sa.Integer(), nullable=False, server_default="8")
