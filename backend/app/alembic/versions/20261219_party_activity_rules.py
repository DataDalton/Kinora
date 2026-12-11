"""party activity rules

Revision ID: party_activity_rules
Revises: party_guest_limit_optional
Create Date: 2026-12-19

Watch parties end by what happens in them instead of at a time limit, so expires_at goes. A
running party that already passed its time limit is ended first, the way the sweep would have
ended it. guest_max_quality becomes quality, the quality the host's player plays, which every
viewer plays at most. end_when_host_leaves holds whether the party ends once the host has been
gone a short while, true unless the host turns it off.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "party_activity_rules"
down_revision: Union[str, None] = "party_guest_limit_optional"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        UPDATE watch_parties SET ended_at = NOW(), end_reason = 'expired'
        WHERE ended_at IS NULL AND expires_at IS NOT NULL AND expires_at <= NOW()
        """)
    op.drop_column("watch_parties", "expires_at")
    op.alter_column("watch_parties", "guest_max_quality", new_column_name="quality")
    op.add_column(
        "watch_parties",
        sa.Column("end_when_host_leaves", sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    op.drop_column("watch_parties", "end_when_host_leaves")
    op.alter_column("watch_parties", "quality", new_column_name="guest_max_quality")
    op.add_column("watch_parties", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
