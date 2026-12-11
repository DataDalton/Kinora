"""playback quality prefs

Revision ID: playback_quality_prefs
Revises: media_segments_markers
Create Date: 2026-12-04

Viewer profiles gain their picture settings and their between-episodes behaviour:
- hdr_mode, how HDR plays. auto shows HDR when the screen and browser support it, alwaysSdr
  always converts to standard dynamic range, preferHdr keeps HDR whenever the browser
  decodes it.
- tone_mapping, the tone mapping curve for HDR converted to SDR, auto or a method name.
- max_quality and remote_max_quality, the highest picture height played on the local
  network and from outside it, original or a height such as 1080.
- auto_skip_intro and auto_skip_credits, which skip detected intros and credits without
  a button press.
- still_watching_after, the episodes played in a row without input before the player asks
  whether anyone is still watching, 0 for never.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "playback_quality_prefs"
down_revision: Union[str, None] = "media_segments_markers"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SETTING_LENGTH = 16
STILL_WATCHING_MAX = 20


def upgrade() -> None:
    columns = [
        sa.Column("hdr_mode", sa.String(SETTING_LENGTH), nullable=False, server_default="auto"),
        sa.Column("tone_mapping", sa.String(SETTING_LENGTH), nullable=False, server_default="auto"),
        sa.Column("max_quality", sa.String(SETTING_LENGTH), nullable=False, server_default="original"),
        sa.Column("remote_max_quality", sa.String(SETTING_LENGTH), nullable=False, server_default="original"),
        sa.Column("auto_skip_intro", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("auto_skip_credits", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("still_watching_after", sa.Integer(), nullable=False, server_default="3"),
    ]
    for column in columns:
        op.add_column("viewer_profiles", column)
    op.create_check_constraint(
        "ck_viewer_profiles_hdr_mode", "viewer_profiles", "hdr_mode IN ('auto', 'alwaysSdr', 'preferHdr')"
    )
    for column in ("max_quality", "remote_max_quality"):
        op.create_check_constraint(
            f"ck_viewer_profiles_{column}",
            "viewer_profiles",
            f"{column} IN ('original', '2160', '1440', '1080', '720', '480')",
        )
    op.create_check_constraint(
        "ck_viewer_profiles_still_watching_after",
        "viewer_profiles",
        f"still_watching_after BETWEEN 0 AND {STILL_WATCHING_MAX}",
    )


def downgrade() -> None:
    for name in ("hdr_mode", "max_quality", "remote_max_quality", "still_watching_after"):
        op.drop_constraint(f"ck_viewer_profiles_{name}", "viewer_profiles", type_="check")
    for name in (
        "still_watching_after",
        "auto_skip_credits",
        "auto_skip_intro",
        "remote_max_quality",
        "max_quality",
        "tone_mapping",
        "hdr_mode",
    ):
        op.drop_column("viewer_profiles", name)
