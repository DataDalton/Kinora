"""let the serving caps for strangers of the global mesh follow spare upload

mesh_settings gains:
- global_serve_limits, auto by default, or custom for the caps set by hand
- global_serve_measure, the last automatic measurement the peers task wrote, read by the node

global_serve_max_peers, global_serve_max_torrents and global_serve_upload_kib become nullable.
In custom mode a null cap means no limit, with the node keeping its fixed connection ceiling.
Their ranges stay as they are. Going down fills a null cap with its old default.

Revision ID: mesh_serve_auto
Revises: mesh_pause
Create Date: 2026-11-27
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "mesh_serve_auto"
down_revision: Union[str, None] = "mesh_pause"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Each cap with the default it had before it became nullable.
CAPS = (
    ("global_serve_max_peers", 4),
    ("global_serve_max_torrents", 3),
    ("global_serve_upload_kib", 512),
)


def upgrade() -> None:
    op.add_column(
        "mesh_settings",
        sa.Column("global_serve_limits", sa.String(length=16), server_default="auto", nullable=False),
    )
    op.create_check_constraint(
        "ck_mesh_settings_global_serve_limits", "mesh_settings", "global_serve_limits IN ('auto', 'custom')"
    )
    op.add_column("mesh_settings", sa.Column("global_serve_measure", postgresql.JSONB(), nullable=True))
    for column, _default in CAPS:
        op.alter_column("mesh_settings", column, nullable=True)


def downgrade() -> None:
    for column, default in CAPS:
        op.execute(f"UPDATE mesh_settings SET {column} = {default} WHERE {column} IS NULL")
        op.alter_column("mesh_settings", column, nullable=False)
    op.drop_column("mesh_settings", "global_serve_measure")
    op.drop_constraint("ck_mesh_settings_global_serve_limits", "mesh_settings", type_="check")
    op.drop_column("mesh_settings", "global_serve_limits")
