"""library tie ins

Revision ID: library_tie_ins
Revises: discovery_features
Create Date: 2026-12-08

Adds what file health, play while downloading and the mesh facts about markers and subtitle
delays keep.

- release_files names the torrent each imported video came from, by library path and info
  hash, so a file's release is known when it is flagged or when members share facts about it.
- file_health_reports holds the playback problems players reported, one row per file, play
  session and kind, with how often the session saw it.
- file_health holds, per file, when its release was flagged, when an admin dismissed the flag
  and how many sessions had reported by then, and when a replacement was asked for.
- mesh_settings gains share and use switches for skip markers and subtitle delays. Like the
  other invite mesh insight switches they are on, and nothing goes out while the mesh is off.
- mesh_marker_facts and mesh_subtitle_offsets hold what members shared, one row per mesh,
  member, torrent and file, and per subtitle track for delays.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "library_tie_ins"
down_revision: Union[str, None] = "discovery_features"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

REPORT_KINDS = ("decode", "segment", "stall")
REPORT_CLIENTS = ("web", "tv")
SWITCHES = (
    ("share_markers", "true"),
    ("use_markers", "true"),
    ("share_subtitle_offsets", "true"),
    ("use_subtitle_offsets", "true"),
)
# Per-mesh choices the new kinds may hold in mesh_share_overrides.
OVERRIDE_KINDS = ("media.markers", "subtitle.offset")


def _inList(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def _fileReference() -> sa.ForeignKey:
    return sa.ForeignKey("media_files.id", ondelete="CASCADE")


def _meshForeignKey() -> sa.Column:
    return sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="CASCADE"), nullable=False)


def _recordColumns() -> list:
    return [
        sa.Column("record_created_at", sa.DateTime(), nullable=False),
        sa.Column("record_seq", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "release_files",
        sa.Column("file_path", sa.Text(), primary_key=True),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("media_type", sa.String(length=20), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
    )
    op.create_index("idx_release_files_hash", "release_files", ["info_hash"])

    op.create_table(
        "file_health_reports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("media_file_id", sa.Integer(), _fileReference(), nullable=False),
        sa.Column("play_session_id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("client", sa.String(length=10), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("position_seconds", sa.Float(), nullable=True),
        sa.Column("detail", sa.String(length=200), nullable=True),
        sa.Column("occurrences", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("first_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.CheckConstraint(_inList("kind", REPORT_KINDS), name="ck_file_health_reports_kind"),
        sa.CheckConstraint(_inList("client", REPORT_CLIENTS), name="ck_file_health_reports_client"),
        sa.UniqueConstraint("media_file_id", "play_session_id", "kind", name="uq_file_health_reports_session"),
    )

    op.create_table(
        "file_health",
        sa.Column("media_file_id", sa.Integer(), _fileReference(), primary_key=True),
        sa.Column("flagged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=True),
        # Sessions that had reported when the flag was dismissed. Only later sessions flag it again.
        sa.Column("dismissed_sessions", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("replacement_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "replacement_requested_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
    )
    op.create_index("idx_file_health_flagged", "file_health", ["flagged_at"])

    for column, default in SWITCHES:
        op.add_column(
            "mesh_settings", sa.Column(column, sa.Boolean(), server_default=sa.text(default), nullable=False)
        )

    op.create_table(
        "mesh_marker_facts",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        # Size in bytes of the video file of the torrent the markers belong to.
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        # One object per marker with its kind and start and end in milliseconds.
        sa.Column("markers", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        *_recordColumns(),
        sa.PrimaryKeyConstraint("mesh_id", "author_key", "info_hash", "file_size", name="pk_mesh_marker_facts"),
    )
    op.create_index("idx_mesh_marker_facts_file", "mesh_marker_facts", ["info_hash", "file_size"])
    op.create_index("idx_mesh_marker_facts_expires", "mesh_marker_facts", ["expires_at"])

    op.create_table(
        "mesh_subtitle_offsets",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        # s:<stream index> for an embedded track, d:<SHA-256 of the file> for a subtitle file.
        sa.Column("track", sa.String(length=80), nullable=False),
        sa.Column("language", sa.String(length=3), nullable=True),
        sa.Column("offset_ms", sa.Integer(), nullable=False),
        *_recordColumns(),
        sa.PrimaryKeyConstraint(
            "mesh_id", "author_key", "info_hash", "file_size", "track", name="pk_mesh_subtitle_offsets"
        ),
    )
    op.create_index("idx_mesh_subtitle_offsets_file", "mesh_subtitle_offsets", ["info_hash", "file_size"])
    op.create_index("idx_mesh_subtitle_offsets_expires", "mesh_subtitle_offsets", ["expires_at"])


def downgrade() -> None:
    op.drop_index("idx_mesh_subtitle_offsets_expires", table_name="mesh_subtitle_offsets")
    op.drop_index("idx_mesh_subtitle_offsets_file", table_name="mesh_subtitle_offsets")
    op.drop_table("mesh_subtitle_offsets")
    op.drop_index("idx_mesh_marker_facts_expires", table_name="mesh_marker_facts")
    op.drop_index("idx_mesh_marker_facts_file", table_name="mesh_marker_facts")
    op.drop_table("mesh_marker_facts")
    op.execute(
        "DELETE FROM mesh_share_overrides WHERE kind IN (" + ", ".join(f"'{kind}'" for kind in OVERRIDE_KINDS) + ")"
    )
    for column, _default in reversed(SWITCHES):
        op.drop_column("mesh_settings", column)
    op.drop_index("idx_file_health_flagged", table_name="file_health")
    op.drop_table("file_health")
    op.drop_table("file_health_reports")
    op.drop_index("idx_release_files_hash", table_name="release_files")
    op.drop_table("release_files")
