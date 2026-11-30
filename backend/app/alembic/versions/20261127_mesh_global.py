"""add the global mesh network layer and network coordinates

mesh_settings gains the global mesh choices, off by default and doing nothing while the mesh is off:
- global_enabled joins the global mesh, which anyone can join without an invite
- global_store_cap_mb caps the space the records held for other global nodes take in all
- global_status holds what the mesh node last reported about the global mesh, for the settings page

Tables:
- mesh_global_nodes holds the global nodes this instance knows, with when it first saw each key,
  which gives the key its weight, and what each answered and asked
- mesh_global_sessions holds when each global node was reachable, for the churn estimate
- mesh_global_records holds the global records this instance holds, its own and those of the
  shards it is responsible for, by shard and item key for range reconciliation
- mesh_global_provide holds the info hashes this instance announces as a provider
- mesh_global_lookups holds lookups asked of the mesh node and their results
- mesh_coordinates holds network coordinates, this instance's own, members' and connected global nodes'

Revision ID: mesh_global
Revises: mesh_backup
Create Date: 2026-11-27
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "mesh_global"
down_revision: Union[str, None] = "mesh_backup"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "mesh_settings", sa.Column("global_enabled", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.add_column("mesh_settings", sa.Column("global_store_cap_mb", sa.Integer(), server_default="64", nullable=False))
    op.add_column("mesh_settings", sa.Column("global_status", postgresql.JSONB(), nullable=True))
    op.add_column("mesh_settings", sa.Column("global_status_at", sa.DateTime(), nullable=True))
    op.create_check_constraint(
        "ck_mesh_settings_global_cap", "mesh_settings", "global_store_cap_mb BETWEEN 16 AND 1024"
    )

    op.create_table(
        "mesh_global_nodes",
        sa.Column("public_key", sa.String(length=64), primary_key=True),
        sa.Column("host", sa.String(length=64), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False),
        sa.Column("verified", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("failures", sa.Integer(), server_default="0", nullable=False),
        sa.Column("answered", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("asked", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("coord", postgresql.JSONB(), nullable=True),
        sa.Column("rtt_ms", sa.Float(), nullable=True),
        sa.CheckConstraint("port BETWEEN 1 AND 65535", name="ck_mesh_global_nodes_port"),
    )
    op.create_index("idx_mesh_global_nodes_seen", "mesh_global_nodes", ["last_seen_at"])

    op.create_table(
        "mesh_global_sessions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("public_key", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("departed", sa.Boolean(), nullable=True),
    )
    op.create_index("idx_mesh_global_sessions_started", "mesh_global_sessions", ["started_at"])
    op.create_index("idx_mesh_global_sessions_key", "mesh_global_sessions", ["public_key", "started_at"])

    op.create_table(
        "mesh_global_records",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("record_id", sa.String(length=64), nullable=False, unique=True),
        sa.Column("shard", sa.Integer(), nullable=False),
        sa.Column("item_key", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("info_hash", sa.String(length=64), nullable=True),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("signature", sa.String(length=128), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("own", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("received_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("pushed_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("shard BETWEEN 0 AND 4095", name="ck_mesh_global_records_shard"),
    )
    op.create_index("idx_mesh_global_records_item", "mesh_global_records", ["shard", "item_key"])
    op.create_index("idx_mesh_global_records_author", "mesh_global_records", ["author_key"])
    op.create_index("idx_mesh_global_records_expires", "mesh_global_records", ["expires_at"])
    op.create_index("idx_mesh_global_records_hash", "mesh_global_records", ["info_hash"])

    op.create_table(
        "mesh_global_provide",
        sa.Column("info_hash", sa.String(length=64), primary_key=True),
        sa.Column("added_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("announced_at", sa.DateTime(), nullable=True),
    )

    op.create_table(
        "mesh_global_lookups",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("mode", sa.String(length=8), nullable=False),
        sa.Column("want", sa.Integer(), server_default="8", nullable=False),
        sa.Column("requested_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("done_at", sa.DateTime(), nullable=True),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("rounds", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.CheckConstraint("mode IN ('node', 'prov', 'rec')", name="ck_mesh_global_lookups_mode"),
        sa.CheckConstraint("want BETWEEN 0 AND 64", name="ck_mesh_global_lookups_want"),
    )
    op.create_index("idx_mesh_global_lookups_open", "mesh_global_lookups", ["done_at", "requested_at"])

    op.create_table(
        "mesh_coordinates",
        sa.Column("public_key", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column("x", sa.Float(), nullable=False),
        sa.Column("y", sa.Float(), nullable=False),
        sa.Column("height", sa.Float(), nullable=False),
        sa.Column("error", sa.Float(), nullable=False),
        sa.Column("rtt_ms", sa.Float(), nullable=True),
        sa.Column("record_seq", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("public_key", "source"),
        sa.CheckConstraint("source IN ('self', 'member', 'global')", name="ck_mesh_coordinates_source"),
    )


def downgrade() -> None:
    op.drop_table("mesh_coordinates")
    op.drop_table("mesh_global_lookups")
    op.drop_table("mesh_global_provide")
    op.drop_table("mesh_global_records")
    op.drop_table("mesh_global_sessions")
    op.drop_table("mesh_global_nodes")
    op.drop_constraint("ck_mesh_settings_global_cap", "mesh_settings", type_="check")
    for column in ("global_status_at", "global_status", "global_store_cap_mb", "global_enabled"):
        op.drop_column("mesh_settings", column)
