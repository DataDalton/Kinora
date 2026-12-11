"""party member profiles

Revision ID: party_member_profiles
Revises: compute_pool
Create Date: 2026-12-10

Adds watch_party_members.profile_id, the viewer profile a member joined with. When the host
moves the party to another item, a member whose profile's content filter hides that item is
sent out of the party instead of being moved onto it. Rows from before have no profile and
are checked against the account's default profile.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "party_member_profiles"
down_revision: Union[str, None] = "compute_pool"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "watch_party_members",
        sa.Column(
            "profile_id",
            sa.Integer(),
            sa.ForeignKey("viewer_profiles.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("watch_party_members", "profile_id")
