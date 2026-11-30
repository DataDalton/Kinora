"""run the mesh from membership and the global switch, and add a pause

mesh_settings.enabled stops being a switch of its own. It holds whether the mesh runs, which
is while this instance is in an invite mesh or the global mesh and the mesh is not paused, see
membership.syncRunFlag. Every reader of enabled keeps working unchanged.

mesh_settings gains paused, false by default. The existing row is paused when it has an invite
mesh or the global mesh on but the mesh was turned off, so the upgrade starts nothing.

Revision ID: mesh_pause
Revises: mesh_default_sharing
Create Date: 2026-11-27
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "mesh_pause"
down_revision: Union[str, None] = "mesh_default_sharing"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("mesh_settings", sa.Column("paused", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.execute("""
        UPDATE mesh_settings SET paused = NOT enabled
            AND (global_enabled OR EXISTS (SELECT 1 FROM meshes WHERE kind = 'invite'))
        """)
    # A row turned on with nothing to run becomes off, as the run rule gives.
    op.execute("""
        UPDATE mesh_settings SET enabled = FALSE
        WHERE enabled AND NOT global_enabled AND NOT EXISTS (SELECT 1 FROM meshes WHERE kind = 'invite')
        """)


def downgrade() -> None:
    # A paused mesh is a mesh turned off, which enabled already holds.
    op.drop_column("mesh_settings", "paused")
