"""what a profile does with repacks and propers

Revision ID: profile_repack_policy
Revises: release_vocab_defaults
Create Date: 2026-11-29

download replaces a library file with a REPACK or PROPER from the same group at the same
resolution, prefer only ranks them above other releases, and ignore does neither. Every
profile starts on download.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "profile_repack_policy"
down_revision: Union[str, None] = "release_vocab_defaults"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "media_profiles",
        sa.Column("repack_policy", sa.String(10), server_default="download", nullable=False),
    )
    op.create_check_constraint(
        "media_profiles_repack_policy_check",
        "media_profiles",
        "repack_policy IN ('download', 'prefer', 'ignore')",
    )


def downgrade() -> None:
    op.drop_constraint("media_profiles_repack_policy_check", "media_profiles", type_="check")
    op.drop_column("media_profiles", "repack_policy")
