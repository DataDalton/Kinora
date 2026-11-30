"""add release truth, shared title matches, subtitle facts, uploader reputation and better-release hints

mesh_settings gains the switches for the new features, all doing nothing while the mesh is off:
- share_truth publishes what each imported release really holds, read from its files, off by
  default since it tells members what this instance downloaded
- use_truth scores a release by what members measured once two of them agree, and shows it in
  manual search
- share_title_matches publishes the library title an unusual release name was matched to by
  hand, off by default
- use_title_matches lets two agreeing members help match an ambiguous release name
- share_subtitles publishes which subtitle went with a release, as facts only, off by default
- use_subtitles shows the subtitle facts of members in manual search
- use_reputation shows uploader and release group reputation computed from what members reported
- use_hints shows releases members have that score higher under this instance's profile than
  the file it has

Each mesh can give every one of them its own choice in mesh_share_overrides.

What members published:
- mesh_release_truth holds one measurement per member and torrent
- mesh_title_matches holds one title match per member and torrent
- mesh_subtitle_facts holds one subtitle fact per member, torrent and subtitle

Revision ID: mesh_insight
Revises: mesh_speed
Create Date: 2026-11-26
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

revision: str = "mesh_insight"
down_revision: Union[str, None] = "mesh_speed"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SWITCHES = (
    ("share_truth", "false"),
    ("use_truth", "true"),
    ("share_title_matches", "false"),
    ("use_title_matches", "true"),
    ("share_subtitles", "false"),
    ("use_subtitles", "true"),
    ("use_reputation", "true"),
    ("use_hints", "true"),
)

# Per-mesh choices the new features may hold in mesh_share_overrides.
OVERRIDE_KINDS = ("release.truth", "title.match", "subtitle.fact", "reputation", "hints")


def _meshForeignKey() -> sa.Column:
    return sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="CASCADE"), nullable=False)


def _recordColumns() -> list:
    return [
        sa.Column("record_created_at", sa.DateTime(), nullable=False),
        sa.Column("record_seq", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    ]


def upgrade() -> None:
    for column, default in SWITCHES:
        op.add_column(
            "mesh_settings", sa.Column(column, sa.Boolean(), server_default=sa.text(default), nullable=False)
        )

    op.create_table(
        "mesh_release_truth",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        # The item the files were imported for, such as movie:tmdb:603, when the member named it.
        sa.Column("media_key", sa.String(length=40), nullable=True),
        sa.Column("season", sa.Integer(), nullable=True),
        sa.Column("episode", sa.Integer(), nullable=True),
        sa.Column("resolution", sa.String(length=8), nullable=True),
        sa.Column("video_codec", sa.String(length=8), nullable=True),
        sa.Column("hdr", sa.String(length=12), nullable=True),
        sa.Column("bit_depth", sa.SmallInteger(), nullable=True),
        # One object per audio stream with its codec, channel count and language.
        sa.Column("audio", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("audio_languages", ARRAY(sa.String(length=3)), nullable=False, server_default="{}"),
        sa.Column("subtitle_languages", ARRAY(sa.String(length=3)), nullable=False, server_default="{}"),
        sa.Column("runtime", sa.Integer(), nullable=True),
        # Whether the resolution the title claims is the one measured. Null when the title claims none.
        sa.Column("matched", sa.Boolean(), nullable=True),
        *_recordColumns(),
        sa.PrimaryKeyConstraint("mesh_id", "author_key", "info_hash", name="pk_mesh_release_truth"),
    )
    op.create_index("idx_mesh_release_truth_hash", "mesh_release_truth", ["info_hash"])
    op.create_index("idx_mesh_release_truth_media", "mesh_release_truth", ["media_key"])
    op.create_index("idx_mesh_release_truth_expires", "mesh_release_truth", ["expires_at"])

    op.create_table(
        "mesh_title_matches",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        # Digest of the normalized release name, see titles.nameDigest.
        sa.Column("name_digest", sa.String(length=64), nullable=False),
        sa.Column("media_key", sa.String(length=40), nullable=False),
        sa.Column("season", sa.Integer(), nullable=True),
        sa.Column("episode", sa.Integer(), nullable=True),
        *_recordColumns(),
        sa.PrimaryKeyConstraint("mesh_id", "author_key", "info_hash", name="pk_mesh_title_matches"),
    )
    op.create_index("idx_mesh_title_matches_hash", "mesh_title_matches", ["info_hash"])
    op.create_index("idx_mesh_title_matches_name", "mesh_title_matches", ["name_digest"])
    op.create_index("idx_mesh_title_matches_expires", "mesh_title_matches", ["expires_at"])

    op.create_table(
        "mesh_subtitle_facts",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        # podnapisi, opensubtitlescom and the other subtitle providers, or bundled for a file
        # that came inside the torrent.
        sa.Column("provider", sa.String(length=20), nullable=False),
        # The provider's subtitle id, or the file digest for a bundled subtitle.
        sa.Column("subject", sa.String(length=64), nullable=False),
        sa.Column("subtitle_id", sa.String(length=64), nullable=True),
        sa.Column("digest", sa.String(length=64), nullable=True),
        sa.Column("language", sa.String(length=3), nullable=False),
        # hash, release, title or bundled, see subtitles.SYNC_LABELS.
        sa.Column("sync", sa.String(length=10), nullable=False),
        sa.Column("season", sa.Integer(), nullable=True),
        sa.Column("episode", sa.Integer(), nullable=True),
        *_recordColumns(),
        sa.PrimaryKeyConstraint(
            "mesh_id", "author_key", "info_hash", "provider", "subject", name="pk_mesh_subtitle_facts"
        ),
    )
    op.create_index("idx_mesh_subtitle_facts_hash", "mesh_subtitle_facts", ["info_hash"])
    op.create_index("idx_mesh_subtitle_facts_expires", "mesh_subtitle_facts", ["expires_at"])


def downgrade() -> None:
    op.drop_index("idx_mesh_subtitle_facts_expires", table_name="mesh_subtitle_facts")
    op.drop_index("idx_mesh_subtitle_facts_hash", table_name="mesh_subtitle_facts")
    op.drop_table("mesh_subtitle_facts")
    op.drop_index("idx_mesh_title_matches_expires", table_name="mesh_title_matches")
    op.drop_index("idx_mesh_title_matches_name", table_name="mesh_title_matches")
    op.drop_index("idx_mesh_title_matches_hash", table_name="mesh_title_matches")
    op.drop_table("mesh_title_matches")
    op.drop_index("idx_mesh_release_truth_expires", table_name="mesh_release_truth")
    op.drop_index("idx_mesh_release_truth_media", table_name="mesh_release_truth")
    op.drop_index("idx_mesh_release_truth_hash", table_name="mesh_release_truth")
    op.drop_table("mesh_release_truth")
    op.execute(
        "DELETE FROM mesh_share_overrides WHERE kind IN (" + ", ".join(f"'{kind}'" for kind in OVERRIDE_KINDS) + ")"
    )
    for column, _default in reversed(SWITCHES):
        op.drop_column("mesh_settings", column)
