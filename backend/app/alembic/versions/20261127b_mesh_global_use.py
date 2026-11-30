"""use the global mesh for downloads, spot checks, the search cache, reports and indexer status

mesh_settings:
- peers_mode and serve_mode take a third value, invite_global, which adds the global mesh to
  the invite meshes. Both stay off by default
- global_serve_max_peers, global_serve_max_torrents and global_serve_upload_kib cap serving
  strangers of the global mesh, lower than what members of invite meshes get

mesh_global_lookups gains the peer mode, which finds the providers of a torrent and asks each
whether this instance may download from it, the anonymous flag, which runs a lookup under a
key made for that one lookup, and the qBittorrent port a peer lookup tells providers.
mesh_global_provide gains the qBittorrent port the providers answer with.

Tables:
- mesh_global_provider_store keeps the provider entries the node holds for others across restarts
- mesh_global_trust holds the spot check outcomes per global key
- mesh_global_reports holds malware and dead reports fetched from the shard of a torrent
- mesh_global_search holds search cache facts fetched from the shard of a popular title
- mesh_global_indexer_status holds what connected global nodes said about the built-in sites
- mesh_global_serving holds the strangers the node let download a torrent, with the bytes moved
- mesh_global_serve_limits holds the upload limits set while strangers download, to restore them
- mesh_global_intros holds the global providers added as peers to each download

Revision ID: mesh_global_use
Revises: mesh_global
Create Date: 2026-11-27
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "mesh_global_use"
down_revision: Union[str, None] = "mesh_global"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MODES = ("peers_mode", "serve_mode")


def upgrade() -> None:
    for column in MODES:
        op.drop_constraint(f"ck_mesh_settings_{column}", "mesh_settings", type_="check")
        op.create_check_constraint(
            f"ck_mesh_settings_{column}", "mesh_settings", f"{column} IN ('off', 'invite', 'invite_global')"
        )
    for column, default, low, high in (
        ("global_serve_max_peers", "4", 1, 16),
        ("global_serve_max_torrents", "3", 1, 20),
        ("global_serve_upload_kib", "512", 16, 102400),
    ):
        op.add_column("mesh_settings", sa.Column(column, sa.Integer(), server_default=default, nullable=False))
        op.create_check_constraint(f"ck_mesh_settings_{column}", "mesh_settings", f"{column} BETWEEN {low} AND {high}")

    op.drop_constraint("ck_mesh_global_lookups_mode", "mesh_global_lookups", type_="check")
    op.create_check_constraint(
        "ck_mesh_global_lookups_mode", "mesh_global_lookups", "mode IN ('node', 'prov', 'rec', 'peer')"
    )
    op.add_column(
        "mesh_global_lookups", sa.Column("anonymous", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.add_column("mesh_global_lookups", sa.Column("port", sa.Integer(), nullable=True))
    op.create_index("idx_mesh_global_lookups_hash", "mesh_global_lookups", ["info_hash", "mode"])
    op.add_column("mesh_global_provide", sa.Column("bt_port", sa.Integer(), nullable=True))

    op.create_table(
        "mesh_global_provider_store",
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("public_key", sa.String(length=64), nullable=False),
        sa.Column("host", sa.String(length=64), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("cached", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.PrimaryKeyConstraint("info_hash", "public_key"),
    )

    op.create_table(
        "mesh_global_trust",
        sa.Column("public_key", sa.String(length=64), primary_key=True),
        sa.Column("passed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_outcome", sa.String(length=16), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "mesh_global_reports",
        sa.Column("record_id", sa.String(length=64), primary_key=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.String(length=16), nullable=True),
        sa.Column("seeders", sa.Integer(), nullable=True),
        sa.Column("leechers", sa.Integer(), nullable=True),
        sa.Column("reported_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('malware', 'dead')", name="ck_mesh_global_reports_kind"),
    )
    op.create_index("idx_mesh_global_reports_hash", "mesh_global_reports", ["info_hash", "kind"])

    op.create_table(
        "mesh_global_search",
        sa.Column("record_id", sa.String(length=64), primary_key=True),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("site", sa.String(length=50), nullable=False),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("searched_at", sa.DateTime(), nullable=False),
        sa.Column("results", sa.Integer(), nullable=False),
        sa.Column("hashes", postgresql.JSONB(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("checked", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_index("idx_mesh_global_search_digest", "mesh_global_search", ["digest", "site"])

    op.create_table(
        "mesh_global_indexer_status",
        sa.Column("public_key", sa.String(length=64), nullable=False),
        sa.Column("site", sa.String(length=50), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("changed_at", sa.DateTime(), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("received_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("public_key", "site"),
        sa.CheckConstraint("state IN ('up', 'down', 'blocked')", name="ck_mesh_global_indexer_status_state"),
    )

    op.create_table(
        "mesh_global_serving",
        sa.Column("public_key", sa.String(length=64), nullable=False),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("host", sa.String(length=64), nullable=False),
        sa.Column("port", sa.Integer(), nullable=True),
        sa.Column("admitted_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("uploaded", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("downloaded", sa.BigInteger(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("public_key", "info_hash"),
    )

    op.create_table(
        "mesh_global_serve_limits",
        sa.Column("info_hash", sa.String(length=64), primary_key=True),
        sa.Column("previous", sa.BigInteger(), nullable=False),
        sa.Column("applied", sa.BigInteger(), nullable=False),
        sa.Column("applied_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("needed_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "mesh_global_intros",
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("host", sa.String(length=64), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False),
        sa.Column("added_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("data_at", sa.DateTime(), nullable=True),
        sa.Column("down_bps", sa.Float(), nullable=True),
        sa.Column("silent", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.PrimaryKeyConstraint("info_hash", "host", "port"),
    )


def downgrade() -> None:
    for table in (
        "mesh_global_intros",
        "mesh_global_serve_limits",
        "mesh_global_serving",
        "mesh_global_indexer_status",
        "mesh_global_search",
        "mesh_global_reports",
        "mesh_global_trust",
        "mesh_global_provider_store",
    ):
        op.drop_table(table)
    op.drop_column("mesh_global_provide", "bt_port")
    op.drop_index("idx_mesh_global_lookups_hash", table_name="mesh_global_lookups")
    op.drop_column("mesh_global_lookups", "port")
    op.drop_column("mesh_global_lookups", "anonymous")
    op.execute("DELETE FROM mesh_global_lookups WHERE mode = 'peer'")
    op.drop_constraint("ck_mesh_global_lookups_mode", "mesh_global_lookups", type_="check")
    op.create_check_constraint("ck_mesh_global_lookups_mode", "mesh_global_lookups", "mode IN ('node', 'prov', 'rec')")
    for column in ("global_serve_upload_kib", "global_serve_max_torrents", "global_serve_max_peers"):
        op.drop_constraint(f"ck_mesh_settings_{column}", "mesh_settings", type_="check")
        op.drop_column("mesh_settings", column)
    for column in MODES:
        op.drop_constraint(f"ck_mesh_settings_{column}", "mesh_settings", type_="check")
        op.execute(f"UPDATE mesh_settings SET {column} = 'invite' WHERE {column} = 'invite_global'")
        op.create_check_constraint(f"ck_mesh_settings_{column}", "mesh_settings", f"{column} IN ('off', 'invite')")
