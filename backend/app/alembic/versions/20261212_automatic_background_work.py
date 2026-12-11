"""automatic background work

Revision ID: automatic_background_work
Revises: library_list_order
Create Date: 2026-12-12

Background media work no longer follows hours of the day. The background work governor runs
it whenever live playback leaves room, so the stored hours become switches or go.

- Media analysis: the media_analysis_hours row becomes media_analysis_enabled. "never", the
  only-when-started-by-hand choice, becomes "false". Every other value, "always", a start-end
  window or a value that cannot be read, ran analysis on its own at some point of the day and
  becomes "true". Without a row the default stays, which is on. The hours row is removed.
- Night prep, shown as prepared copies: night_prep_enabled already holds the switch and keeps
  its value whatever the hours were, so a pass that was on stays on. night_prep_hours is
  dropped.
- Compute pool workers: the hours column is dropped. Every worker takes live conversions
  whenever it is on and background jobs while it reports its machine idle. Its on or off
  switch keeps its value, since no hours choice could turn a worker off.

The downgrade puts the columns and the hours row back with their old defaults, writing
"never" for analysis that was off and the default window for analysis that was on.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "automatic_background_work"
down_revision: Union[str, None] = "library_list_order"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

HOURS_KEY = "media_analysis_hours"
ENABLED_KEY = "media_analysis_enabled"
DEFAULT_HOURS = "1-7"
ENABLED_DESCRIPTION = (
    "Finds intros, recaps and credits, makes seek bar thumbnails and measures music on its own "
    "whenever the server has room."
)
HOURS_DESCRIPTION = (
    "Hours of the day, in server time, when the server looks for intros and credits and makes seek bar "
    "thumbnails. Written as start-end such as 1-7, always, or never."
)


def upgrade() -> None:
    op.execute(sa.text("""
            INSERT INTO app_settings (key, value, value_type, is_encrypted, category, description)
            SELECT :enabledKey,
                CASE WHEN lower(trim(coalesce(value, ''))) = 'never' THEN 'false' ELSE 'true' END,
                'boolean', FALSE, 'playback', :description
            FROM app_settings WHERE key = :hoursKey
            ON CONFLICT (key) DO NOTHING
            """).bindparams(enabledKey=ENABLED_KEY, hoursKey=HOURS_KEY, description=ENABLED_DESCRIPTION))
    op.execute(sa.text("DELETE FROM app_settings WHERE key = :hoursKey").bindparams(hoursKey=HOURS_KEY))
    op.drop_column("pool_settings", "night_prep_hours")
    op.drop_column("pool_workers", "hours")


def downgrade() -> None:
    op.add_column("pool_workers", sa.Column("hours", sa.Text(), nullable=False, server_default="always"))
    op.add_column(
        "pool_settings", sa.Column("night_prep_hours", sa.Text(), nullable=False, server_default=DEFAULT_HOURS)
    )
    op.execute(
        sa.text("""
            INSERT INTO app_settings (key, value, value_type, is_encrypted, category, description)
            SELECT :hoursKey,
                CASE WHEN lower(trim(coalesce(value, ''))) = 'false' THEN 'never' ELSE :defaultHours END,
                'string', FALSE, 'playback', :description
            FROM app_settings WHERE key = :enabledKey
            ON CONFLICT (key) DO NOTHING
            """).bindparams(
            enabledKey=ENABLED_KEY, hoursKey=HOURS_KEY, defaultHours=DEFAULT_HOURS, description=HOURS_DESCRIPTION
        )
    )
    op.execute(sa.text("DELETE FROM app_settings WHERE key = :enabledKey").bindparams(enabledKey=ENABLED_KEY))
