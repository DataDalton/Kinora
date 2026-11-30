"""turn the invite mesh sharing switches and download modes on by default

Columns of mesh_settings whose default changes from off to on:
- share_truth, share_title_matches, share_subtitles, share_confirmations and share_speed
- raise_upload_slots
- have_mode becomes invite
- peers_mode and serve_mode become invite_global

The mesh itself, the global mesh, seed help and the backup switches keep their off defaults,
so nothing is shared or used until the mesh is turned on. The existing settings row takes
the new value for each column that still holds the old default.

Revision ID: mesh_default_sharing
Revises: mesh_global_evidence
Create Date: 2026-11-27
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "mesh_default_sharing"
down_revision: Union[str, None] = "mesh_global_evidence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Each column with its old default and its new default, as SQL literals.
DEFAULTS = (
    ("share_truth", "false", "true"),
    ("share_title_matches", "false", "true"),
    ("share_subtitles", "false", "true"),
    ("share_confirmations", "false", "true"),
    ("share_speed", "false", "true"),
    ("raise_upload_slots", "false", "true"),
    ("have_mode", "'off'", "'invite'"),
    ("peers_mode", "'off'", "'invite_global'"),
    ("serve_mode", "'off'", "'invite_global'"),
)


def _apply(fromIndex: int, toIndex: int) -> None:
    for entry in DEFAULTS:
        column, previous, value = entry[0], entry[fromIndex], entry[toIndex]
        op.alter_column("mesh_settings", column, server_default=sa.text(value))
        op.execute(f"UPDATE mesh_settings SET {column} = {value} WHERE {column} = {previous}")


def upgrade() -> None:
    _apply(1, 2)


def downgrade() -> None:
    _apply(2, 1)
