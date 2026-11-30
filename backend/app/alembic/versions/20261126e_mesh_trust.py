"""add local malware verification, co-owners, key rotation, forget requests and per-mesh sharing

mesh_malware_checks holds one row per torrent another member reported as malware. A Celery
task adds each torrent to qBittorrent for its metadata only, reads the file list, runs
Kinora's own forbidden file rules, and removes the metadata-only torrent again. The row
keeps the result, and mesh_malware_reports.verdict keeps what the result means for each
member's report.

mesh_members gains the roles and states the new record kinds define:
- is_owner marks the mesh owner. The owner named in an invite is the trust anchor, and
  meshes.owner_key keeps that key. A rotation moves is_owner to the new key and keeps the
  anchor, and a self-revoke by the owner hands it to the first co-owner.
- is_coowner marks a key the owner named as co-owner.
- rotated_to is set on a key that was replaced by key.rotate. revoked_at and rotated_seq then
  hold the created time and seq of the rotation record, and the records the key wrote before
  it, by created time and then seq, stay valid.
- forgotten_at is the time of the key's forget record. Its records written up to then are
  deleted and refused, apart from the membership records the mesh needs.

mesh_settings keeps the previous key after a rotation or a self-revoke, so the mesh node
can still reach members that have not seen the change.

meshes.leave_requested_at marks a mesh this instance is leaving with a forget request. The
mesh node deletes it once the request had time to reach the members.

mesh_share_overrides and mesh_indexer_overrides hold the per-mesh sharing choices. A kind or
an indexer without a row in a mesh follows the global setting.

Revision ID: mesh_trust
Revises: mesh_transport
Create Date: 2026-11-26
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "mesh_trust"
down_revision: Union[str, None] = "mesh_transport"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _meshId() -> sa.Column:
    return sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "mesh_malware_checks",
        sa.Column("info_hash", sa.String(length=64), primary_key=True),
        # pending, fetching, confirmed, unconfirmed or unavailable
        sa.Column("state", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        # True while qBittorrent holds a metadata-only torrent this check added and must remove.
        sa.Column("added_torrent", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("checked_at", sa.DateTime(), nullable=True),
        sa.Column("file_count", sa.Integer(), nullable=True),
        sa.Column("forbidden_files", JSONB(), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("idx_mesh_malware_checks_due", "mesh_malware_checks", ["state", "next_attempt_at"])
    # pending, confirmed, contradicted or unverifiable
    op.add_column(
        "mesh_malware_reports", sa.Column("verdict", sa.String(length=16), server_default="pending", nullable=False)
    )
    op.execute("""
        INSERT INTO mesh_malware_checks (info_hash)
        SELECT DISTINCT r.info_hash FROM mesh_malware_reports r
        WHERE r.author_key IS DISTINCT FROM (SELECT public_key FROM mesh_settings WHERE id = 1)
        ON CONFLICT DO NOTHING
        """)

    op.add_column("mesh_members", sa.Column("is_owner", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column(
        "mesh_members", sa.Column("is_coowner", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )
    op.add_column("mesh_members", sa.Column("rotated_to", sa.String(length=64), nullable=True))
    op.add_column("mesh_members", sa.Column("rotated_seq", sa.BigInteger(), nullable=True))
    op.add_column("mesh_members", sa.Column("forgotten_at", sa.DateTime(), nullable=True))
    op.execute("""
        UPDATE mesh_members mm SET is_owner = TRUE FROM meshes m
        WHERE mm.mesh_id = m.id AND mm.public_key = m.owner_key
        """)

    op.add_column("mesh_settings", sa.Column("retired_public_key", sa.String(length=64), nullable=True))
    op.add_column("mesh_settings", sa.Column("retired_private_key", sa.Text(), nullable=True))
    op.add_column("mesh_settings", sa.Column("retired_at", sa.DateTime(), nullable=True))
    # rotated or revoked
    op.add_column("mesh_settings", sa.Column("retired_reason", sa.String(length=16), nullable=True))

    op.add_column("meshes", sa.Column("leave_requested_at", sa.DateTime(), nullable=True))

    op.create_table(
        "mesh_share_overrides",
        _meshId(),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("share", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("mesh_id", "kind", name="pk_mesh_share_overrides"),
    )
    op.create_table(
        "mesh_indexer_overrides",
        _meshId(),
        sa.Column("indexer", sa.String(length=100), nullable=False),
        sa.Column("share", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("mesh_id", "indexer", name="pk_mesh_indexer_overrides"),
    )


def downgrade() -> None:
    op.drop_table("mesh_indexer_overrides")
    op.drop_table("mesh_share_overrides")
    op.drop_column("meshes", "leave_requested_at")
    for column in ("retired_reason", "retired_at", "retired_private_key", "retired_public_key"):
        op.drop_column("mesh_settings", column)
    for column in ("forgotten_at", "rotated_seq", "rotated_to", "is_coowner", "is_owner"):
        op.drop_column("mesh_members", column)
    op.drop_column("mesh_malware_reports", "verdict")
    op.drop_index("idx_mesh_malware_checks_due", table_name="mesh_malware_checks")
    op.drop_table("mesh_malware_checks")
