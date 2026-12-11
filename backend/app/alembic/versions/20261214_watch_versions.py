"""watch versions

Revision ID: watch_versions
Revises: watch_detail_extras
Create Date: 2026-12-14

show_preferences remembers the version a viewer profile picked for a movie, or for a show or
anime across its episodes. version_resolution, version_hdr and version_edition hold the picked
version's resolution, HDR format and edition, with an empty string for a field the version does
not have. version_resolution is null when no version is remembered.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "watch_versions"
down_revision: Union[str, None] = "watch_detail_extras"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

VERSION_COLUMNS = ("version_resolution", "version_hdr", "version_edition")


def upgrade() -> None:
    for column in VERSION_COLUMNS:
        op.add_column("show_preferences", sa.Column(column, sa.String(length=40), nullable=True))


def downgrade() -> None:
    for column in reversed(VERSION_COLUMNS):
        op.drop_column("show_preferences", column)
