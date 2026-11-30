"""keep global release facts as evidence, and hold automatic downloads with a fresh malware report

Tables:
- mesh_global_release_facts holds the entries of release.hashed records fetched from the shard
  of a torrent, by hash, with the title digest, the built-in site and the author key's weight
  as the node saw it. No readable title is ever stored
- mesh_download_holds holds the automatic downloads waiting for the local check of a fresh
  malware report, with the plain reason shown in the activity page, until the check finishes
  or the hold time runs out

Revision ID: mesh_global_evidence
Revises: mesh_global_use
Create Date: 2026-11-27
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "mesh_global_evidence"
down_revision: Union[str, None] = "mesh_global_use"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mesh_global_release_facts",
        sa.Column("record_id", sa.String(length=64), nullable=False),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("site", sa.String(length=50), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("seen_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("record_id", "info_hash"),
    )
    op.create_index("idx_mesh_global_release_facts_hash", "mesh_global_release_facts", ["info_hash", "site"])

    op.create_table(
        "mesh_download_holds",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("media_type", sa.String(length=16), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("state", sa.String(length=16), server_default="held", nullable=False),
        sa.Column("held_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("hold_until", sa.DateTime(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("state IN ('held', 'released', 'blocked', 'expired')", name="ck_mesh_download_holds_state"),
        sa.UniqueConstraint("info_hash", "media_type", "media_id", name="uq_mesh_download_holds_item"),
    )
    op.create_index("idx_mesh_download_holds_state", "mesh_download_holds", ["state", "hold_until"])


def downgrade() -> None:
    op.drop_table("mesh_download_holds")
    op.drop_table("mesh_global_release_facts")
