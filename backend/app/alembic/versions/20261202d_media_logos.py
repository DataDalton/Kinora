"""media logos

Revision ID: media_logos
Revises: watch_collections
Create Date: 2026-12-02

Movies, shows and anime gain logo_path, the TMDB file path of the title logo Watch mode shows
in place of the plain title. The logo is fetched with the other metadata details, so items
with a TMDB id and no logo have their metadata_extras_at cleared and the details backfill
visits them again.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "media_logos"
down_revision: Union[str, None] = "watch_collections"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOGO_TABLES = ("movies", "shows", "anime")
LOGO_PATH_LENGTH = 255


def upgrade() -> None:
    for table in LOGO_TABLES:
        op.add_column(table, sa.Column("logo_path", sa.String(length=LOGO_PATH_LENGTH), nullable=True))
        op.execute(
            f"UPDATE {table} SET metadata_extras_at = NULL "
            "WHERE logo_path IS NULL AND tmdb_id IS NOT NULL AND metadata_extras_at IS NOT NULL"
        )


def downgrade() -> None:
    for table in reversed(LOGO_TABLES):
        op.drop_column(table, "logo_path")
