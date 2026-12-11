"""compute pool

Revision ID: compute_pool
Revises: library_tie_ins
Create Date: 2026-12-09

Adds what the compute pool and night prep keep.

- pool_settings is one row with the pool's own Ed25519 key, Fernet encrypted like the mesh
  key, the main server's benchmark, and the night prep switch, disk cap and hours.
- pool_pairing_codes holds the pairing codes shown in Kinora, by hash, until one is used or
  expires.
- pool_workers holds each paired machine, by its public key, with its name, on or off
  switch, hours, hardware and benchmark.
- night_prep_copies holds the smaller compatible copies night prep made in the stream cache,
  one per file, with the source size and modification time they were made from. Files that
  need no copy and files whose copy failed get a row too, so a pass looks at each file once
  until it changes.
- content_bitrate_needs holds the measured bitrate need of each file, the factor the
  bitrate-by-content rule multiplies conversion bitrates by.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "compute_pool"
down_revision: Union[str, None] = "library_tie_ins"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NOW_UTC = sa.text("(now() AT TIME ZONE 'UTC')")
COPY_STATES = ("ready", "failed", "skipped")


def _fileReference() -> sa.ForeignKey:
    return sa.ForeignKey("media_files.id", ondelete="CASCADE")


def upgrade() -> None:
    op.create_table(
        "pool_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("public_key", sa.Text(), nullable=True),
        sa.Column("private_key", sa.Text(), nullable=True),
        sa.Column("server_benchmark", JSONB(), nullable=True),
        sa.Column("server_benchmarked_at", sa.DateTime(), nullable=True),
        sa.Column("night_prep_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("night_prep_max_bytes", sa.BigInteger(), nullable=False, server_default=str(50 * 1024**3)),
        sa.Column("night_prep_hours", sa.Text(), nullable=False, server_default="1-7"),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=NOW_UTC),
        sa.CheckConstraint("id = 1", name="ck_pool_settings_single_row"),
        sa.CheckConstraint("night_prep_max_bytes >= 0", name="ck_pool_settings_night_prep_cap"),
    )
    op.execute("INSERT INTO pool_settings (id) VALUES (1)")

    op.create_table(
        "pool_pairing_codes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=NOW_UTC),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
    )

    op.create_table(
        "pool_workers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("public_key", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("hours", sa.Text(), nullable=False, server_default="always"),
        sa.Column("hardware", JSONB(), nullable=True),
        sa.Column("benchmark", JSONB(), nullable=True),
        sa.Column("benchmarked_at", sa.DateTime(), nullable=True),
        sa.Column("version", sa.Text(), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("paired_at", sa.DateTime(), nullable=False, server_default=NOW_UTC),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 64", name="ck_pool_workers_name"),
    )

    op.create_table(
        "night_prep_copies",
        sa.Column("file_id", sa.Integer(), _fileReference(), primary_key=True),
        sa.Column("source_size", sa.BigInteger(), nullable=False),
        sa.Column("source_mtime_ns", sa.BigInteger(), nullable=False),
        sa.Column("audio_index", sa.Integer(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("video_bitrate", sa.Integer(), nullable=True),
        sa.Column("audio_bitrate", sa.Integer(), nullable=True),
        sa.Column("audio_channels", sa.Integer(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("machine", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("seconds", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=NOW_UTC),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            f"status IN ({', '.join(repr(state) for state in COPY_STATES)})", name="ck_night_prep_status"
        ),
    )
    op.create_index("ix_night_prep_copies_status", "night_prep_copies", ["status"])

    op.create_table(
        "content_bitrate_needs",
        sa.Column("file_id", sa.Integer(), _fileReference(), primary_key=True),
        sa.Column("source_size", sa.BigInteger(), nullable=False),
        sa.Column("factor", sa.Float(), nullable=False),
        sa.Column("measured_bitrate", sa.Integer(), nullable=False),
        sa.Column("measured_at", sa.DateTime(), nullable=False, server_default=NOW_UTC),
        sa.CheckConstraint("factor > 0", name="ck_content_bitrate_factor"),
    )


def downgrade() -> None:
    op.drop_table("content_bitrate_needs")
    op.drop_index("ix_night_prep_copies_status", table_name="night_prep_copies")
    op.drop_table("night_prep_copies")
    op.drop_table("pool_workers")
    op.drop_table("pool_pairing_codes")
    op.drop_table("pool_settings")
