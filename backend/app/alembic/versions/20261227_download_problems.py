"""Remember raised problems, and stop undated past episodes from counting as future ones

raised_conditions holds one row per problem Kinora told someone about, such as a full disk, for
as long as the problem lasts, so each is announced once.

AniList gives no air date for most episodes of older anime. Those episodes now count as aired once
the anime finished or a later episode aired. An anime that monitors future episodes only had them
monitored as if they were still to come, so they are unmonitored here and nothing old is downloaded.

Revision ID: download_problems
Revises: continue_hidden
Create Date: 2026-12-27
"""

import sqlalchemy as sa
from alembic import op

revision = "download_problems"
down_revision = "continue_hidden"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "raised_conditions",
        sa.Column("key", sa.String(200), primary_key=True),
        sa.Column("detail", sa.BigInteger(), nullable=True),
        sa.Column("raised_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.execute("""
        UPDATE anime_episodes e SET monitored = FALSE, updated_at = NOW()
        FROM anime a
        WHERE a.id = e.anime_id AND a.episode_monitoring = 'future' AND e.monitored AND NOT e.has_file
          AND e.air_date IS NULL
          AND (a.metadata_status IN ('FINISHED', 'CANCELLED') OR EXISTS (
              SELECT 1 FROM anime_episodes later WHERE later.anime_id = e.anime_id
                AND later.episode_number > e.episode_number AND later.air_date <= CURRENT_DATE))
        """)


def downgrade() -> None:
    op.drop_table("raised_conditions")
