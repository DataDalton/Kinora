"""add the mesh safety reports

Three kinds of record let mesh members warn each other about torrents and sites:
malware reports, dead torrent reports and indexer status. mesh_settings gains a share
and a use switch for each, on by default, and all of them do nothing while the mesh is off.

Received reports are kept one row per mesh, torrent or site, and reporting member, so a
member's reports stop counting the moment it is removed and a mesh's reports go when the
mesh is left. Reports are counted across members when they are read.

mesh_dead_checks holds the stalled torrents this instance is checking. The seeding rules
add a torrent once it has stalled with no peers, and the mesh node, which runs inside the
VPN network, scrapes its public trackers and writes a dead report when they confirm no
seeders. mesh_indexer_state holds the last state of each built-in indexer and the last
state shared, so only changes are shared.

Revision ID: mesh_safety
Revises: mesh_foundation
Create Date: 2026-11-26
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "mesh_safety"
down_revision: Union[str, None] = "mesh_foundation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FEATURE_COLUMNS = (
    "share_malware",
    "use_malware",
    "share_dead",
    "use_dead",
    "share_indexer_status",
    "use_indexer_status",
)


def _meshId() -> sa.Column:
    return sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    for column in FEATURE_COLUMNS:
        op.add_column("mesh_settings", sa.Column(column, sa.Boolean(), server_default=sa.text("true"), nullable=False))

    op.create_table(
        "mesh_malware_reports",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        _meshId(),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.String(length=16), nullable=False),
        sa.Column("first_reported_at", sa.DateTime(), nullable=False),
        sa.Column("last_reported_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("mesh_id", "info_hash", "author_key", "reason", name="uq_mesh_malware_reports"),
    )
    op.create_index("idx_mesh_malware_reports_hash", "mesh_malware_reports", ["info_hash"])

    op.create_table(
        "mesh_dead_reports",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        _meshId(),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("seeders", sa.Integer(), nullable=False),
        sa.Column("leechers", sa.Integer(), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("reported_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("mesh_id", "info_hash", "author_key", name="uq_mesh_dead_reports"),
    )
    op.create_index("idx_mesh_dead_reports_hash", "mesh_dead_reports", ["info_hash"])

    op.create_table(
        "mesh_indexer_reports",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        _meshId(),
        sa.Column("site", sa.String(length=50), nullable=False),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("reported_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("mesh_id", "site", "author_key", name="uq_mesh_indexer_reports"),
    )

    op.create_table(
        "mesh_dead_checks",
        sa.Column("info_hash", sa.String(length=64), primary_key=True),
        sa.Column("stalled_since", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        # Set by the seeding rules to ask the mesh node for a scrape of these trackers.
        sa.Column("trackers", JSONB(), nullable=True),
        sa.Column("requested_at", sa.DateTime(), nullable=True),
        # Written by the mesh node when the scrape finishes.
        sa.Column("scraped_at", sa.DateTime(), nullable=True),
        sa.Column("seeders", sa.Integer(), nullable=True),
        sa.Column("leechers", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("reported_at", sa.DateTime(), nullable=True),
    )
    op.create_index("idx_mesh_dead_checks_requested", "mesh_dead_checks", ["requested_at"])

    op.create_table(
        "mesh_indexer_state",
        sa.Column("site", sa.String(length=50), primary_key=True),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("changed_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("published_state", sa.String(length=16), nullable=True),
        sa.Column("published_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("mesh_indexer_state")
    op.drop_index("idx_mesh_dead_checks_requested", table_name="mesh_dead_checks")
    op.drop_table("mesh_dead_checks")
    op.drop_table("mesh_indexer_reports")
    op.drop_index("idx_mesh_dead_reports_hash", table_name="mesh_dead_reports")
    op.drop_table("mesh_dead_reports")
    op.drop_index("idx_mesh_malware_reports_hash", table_name="mesh_malware_reports")
    op.drop_table("mesh_malware_reports")
    for column in reversed(FEATURE_COLUMNS):
        op.drop_column("mesh_settings", column)
