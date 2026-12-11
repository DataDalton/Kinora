"""media probe details

Revision ID: media_probe_details
Revises: user_sessions
Create Date: 2026-12-01

The player needs more of each file's probe than the file panel shows. Every media_files row
gains its duration, overall bit rate, frame rate, HDR type with the Dolby Vision profile and
base layer compatibility, every stream with its flags, the chapters, and the video keyframe
times stored as zlib compressed little endian float64 seconds. probe_version names the probe
layout a row was written with, so rows from an older layout are probed again. probed_at and
keyframes_probed_at record the last attempt, and keyframes_error the reason a keyframe read
failed, so a failing file is retried later instead of on every pass.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "media_probe_details"
down_revision: Union[str, None] = "user_sessions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMNS = (
    ("duration_seconds", sa.Float()),
    ("bit_rate", sa.BigInteger()),
    ("video_fps", sa.Float()),
    ("hdr_type", sa.String(length=20)),
    ("dv_profile", sa.SmallInteger()),
    ("dv_bl_compat_id", sa.SmallInteger()),
    ("streams", JSONB()),
    ("chapters", JSONB()),
    ("keyframes", sa.LargeBinary()),
    ("keyframes_error", sa.Text()),
    ("probe_version", sa.SmallInteger()),
    ("probed_at", sa.DateTime(timezone=True)),
    ("keyframes_probed_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    for name, columnType in COLUMNS:
        op.add_column("media_files", sa.Column(name, columnType, nullable=True))


def downgrade() -> None:
    for name, _columnType in reversed(COLUMNS):
        op.drop_column("media_files", name)
