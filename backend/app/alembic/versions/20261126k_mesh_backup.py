"""add the encrypted settings backup held by invite mesh members, and the link state for the health view

meshes gains kind, invite for every mesh so far. Only invite meshes ever carry settings
backups, and the global meshes added later get kind global.

mesh_settings gains the backup choices, all off by default and doing nothing while the mesh is off:
- backup_store places this instance's encrypted settings backup with members of invite meshes
- backup_hold holds the encrypted settings backups of members of invite meshes
- backup_hold_cap_kb caps the space the backups held for members take in all
- backup_copies is how many members hold this instance's backup
- backup_include_key puts the mesh key backup inside the settings backup

Each mesh can give backup and backuphold its own choice in mesh_share_overrides.

Tables:
- mesh_backup_own holds this instance's newest encrypted settings backup. The password is never stored
- mesh_backup_placements holds which member holds which version of it
- mesh_backup_holders holds each member's newest backup.hold record, whether it holds backups
- mesh_backup_held holds the encrypted backups this instance holds for members, one per member key
- mesh_backup_fetch holds a backup fetched back from members for a restore, and the request for it
- mesh_link_state holds the members the mesh node is connected to now, with the ping time of each link

Revision ID: mesh_backup
Revises: mesh_serve
Create Date: 2026-11-26
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "mesh_backup"
down_revision: Union[str, None] = "mesh_serve"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OVERRIDE_KINDS = ("backup", "backuphold")


def _meshForeignKey(nullable: bool = False) -> sa.Column:
    return sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="CASCADE"), nullable=nullable)


def upgrade() -> None:
    op.add_column("meshes", sa.Column("kind", sa.String(length=16), server_default="invite", nullable=False))
    op.create_check_constraint("ck_meshes_kind", "meshes", "kind IN ('invite', 'global')")

    for column in ("backup_store", "backup_hold", "backup_include_key"):
        op.add_column("mesh_settings", sa.Column(column, sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column(
        "mesh_settings", sa.Column("backup_hold_cap_kb", sa.Integer(), server_default="2048", nullable=False)
    )
    op.add_column("mesh_settings", sa.Column("backup_copies", sa.Integer(), server_default="3", nullable=False))
    op.create_check_constraint(
        "ck_mesh_settings_backup_caps",
        "mesh_settings",
        "backup_hold_cap_kb BETWEEN 256 AND 65536 AND backup_copies BETWEEN 1 AND 8",
    )

    op.create_table(
        "mesh_backup_own",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("serial", sa.BigInteger(), nullable=False),
        sa.Column("blob", sa.Text(), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("includes_key", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_mesh_backup_own_single"),
    )
    op.create_table(
        "mesh_backup_placements",
        sa.Column("holder_key", sa.String(length=64), primary_key=True),
        sa.Column("serial", sa.BigInteger(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        sa.Column("refused_at", sa.DateTime(), nullable=True),
        sa.Column("reason", sa.String(length=200), nullable=True),
    )
    op.create_table(
        "mesh_backup_holders",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("holding", sa.Boolean(), nullable=False),
        sa.Column("record_created_at", sa.DateTime(), nullable=False),
        sa.Column("record_seq", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("mesh_id", "author_key"),
    )
    op.create_table(
        "mesh_backup_held",
        sa.Column("owner_key", sa.String(length=64), primary_key=True),
        _meshForeignKey(),
        sa.Column("serial", sa.BigInteger(), nullable=False),
        sa.Column("blob", sa.Text(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("stored_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "mesh_backup_fetch",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("requested_at", sa.DateTime(), nullable=True),
        sa.Column("serial", sa.BigInteger(), nullable=True),
        sa.Column("blob", sa.Text(), nullable=True),
        sa.Column("holder_key", sa.String(length=64), nullable=True),
        sa.Column("fetched_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_mesh_backup_fetch_single"),
    )
    op.create_table(
        "mesh_link_state",
        _meshForeignKey(),
        sa.Column("public_key", sa.String(length=64), nullable=False),
        sa.Column("rtt_ms", sa.Float(), nullable=True),
        sa.Column("outbound", sa.Boolean(), nullable=False),
        sa.Column("connected_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("mesh_id", "public_key"),
    )


def downgrade() -> None:
    op.drop_table("mesh_link_state")
    op.drop_table("mesh_backup_fetch")
    op.drop_table("mesh_backup_held")
    op.drop_table("mesh_backup_holders")
    op.drop_table("mesh_backup_placements")
    op.drop_table("mesh_backup_own")
    op.execute(
        "DELETE FROM mesh_share_overrides WHERE kind IN (" + ", ".join(f"'{kind}'" for kind in OVERRIDE_KINDS) + ")"
    )
    op.drop_constraint("ck_mesh_settings_backup_caps", "mesh_settings", type_="check")
    for column in ("backup_copies", "backup_hold_cap_kb", "backup_include_key", "backup_hold", "backup_store"):
        op.drop_column("mesh_settings", column)
    op.drop_constraint("ck_meshes_kind", "meshes", type_="check")
    op.drop_column("meshes", "kind")
