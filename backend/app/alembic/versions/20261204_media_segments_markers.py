"""media segments markers

Revision ID: media_segments_markers
Revises: watch_scaling
Create Date: 2026-12-04

Adds what media analysis finds in library videos.

media_markers holds intro, recap, credits and preview stretches of a file in seconds, with the
confidence of the finding and where it came from. media_thumbnails holds the layout of a file's
seek bar thumbnail sheets and the stream cache folder they sit in. media_analysis records, per
file, when it was analyzed, the file size it saw, why it failed, and the audio fingerprints of
its opening and closing regions, which later episodes of the season are compared against.
Rows of all three go with their media_files row.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "media_segments_markers"
down_revision: Union[str, None] = "watch_scaling"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MARKER_KINDS = ("intro", "recap", "credits", "preview")
MARKER_SOURCES = ("chapters", "fingerprint", "blackframes", "manual", "mesh")


def _inList(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def fileReference() -> sa.ForeignKey:
    return sa.ForeignKey("media_files.id", ondelete="CASCADE")


def upgrade() -> None:
    op.create_table(
        "media_markers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("media_file_id", sa.Integer(), fileReference(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("start_seconds", sa.Float(), nullable=False),
        sa.Column("end_seconds", sa.Float(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.CheckConstraint(_inList("kind", MARKER_KINDS), name="ck_media_markers_kind"),
        sa.CheckConstraint(_inList("source", MARKER_SOURCES), name="ck_media_markers_source"),
        sa.CheckConstraint("end_seconds > start_seconds AND start_seconds >= 0", name="ck_media_markers_span"),
        sa.CheckConstraint("confidence >= 0 AND confidence <= 1", name="ck_media_markers_confidence"),
    )
    op.create_index("idx_media_markers_file", "media_markers", ["media_file_id", "kind"])

    op.create_table(
        "media_thumbnails",
        sa.Column("media_file_id", sa.Integer(), fileReference(), primary_key=True),
        sa.Column("interval_seconds", sa.Float(), nullable=False),
        sa.Column("columns", sa.Integer(), nullable=False),
        sa.Column("rows", sa.Integer(), nullable=False),
        sa.Column("tile_width", sa.Integer(), nullable=False),
        sa.Column("tile_height", sa.Integer(), nullable=False),
        sa.Column("sheet_count", sa.Integer(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
    )

    op.create_table(
        "media_analysis",
        sa.Column("media_file_id", sa.Integer(), fileReference(), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("file_size", sa.BigInteger(), nullable=True),
        sa.Column("analyzed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("peer_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stale", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("opening_fingerprint", postgresql.BYTEA(), nullable=True),
        sa.Column("closing_fingerprint", postgresql.BYTEA(), nullable=True),
        sa.Column("closing_start_seconds", sa.Float(), nullable=True),
        sa.Column("fingerprint_size", sa.BigInteger(), nullable=True),
        sa.Column("thumbnails_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("thumbnails_error", sa.Text(), nullable=True),
        sa.Column("thumbnails_failed_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("media_analysis")
    op.drop_table("media_thumbnails")
    op.drop_index("idx_media_markers_file", table_name="media_markers")
    op.drop_table("media_markers")
