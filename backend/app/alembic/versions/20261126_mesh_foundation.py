"""add the Kinora mesh foundation

mesh_settings holds the single row of instance-wide mesh state, including the instance's
Ed25519 signing key. The private key is Fernet-encrypted with the same key as the other
secret settings.

meshes are the invite meshes this instance belongs to. mesh_members is the member list
each instance rebuilds from the signed member records, together with the latest address
each member published. mesh_records stores every signed record received or written, keyed
by the digest of its canonical form so a record is stored once however many peers send it.

mesh_invites holds only a digest of each invite secret, so a database read cannot be
turned into a working invite. mesh_join_requests holds a received invite until an admin
confirms the join.

mesh_activity is the log the Mesh settings page shows, including records kept private.

indexer_sharing records an administrator's choice for whether releases from an indexer may
be shared. Indexers without a row use the default for their kind.

releases.mesh_source is the first indexer allowed to share that listed the release, and is
the only site name the mesh ever sends. releases.private_torrent is true once the torrent
was found to carry the private flag. Neither is ever cleared, so a release seen on a public
site stays shareable under that site's name, and a private torrent is never shared.

Revision ID: mesh_foundation
Revises: profile_release_rules
Create Date: 2026-11-26
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "mesh_foundation"
down_revision: Union[str, None] = "profile_release_rules"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mesh_settings",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("display_name", sa.String(length=64), nullable=True),
        sa.Column("public_key", sa.String(length=64), nullable=True),
        sa.Column("private_key", sa.Text(), nullable=True),
        # Written by the mesh node so the settings page can show whether it is running and
        # which address it published.
        sa.Column("node_seen_at", sa.DateTime(), nullable=True),
        sa.Column("node_host", sa.String(length=64), nullable=True),
        sa.Column("node_port", sa.Integer(), nullable=True),
        sa.Column("node_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_mesh_settings_single_row"),
    )
    op.execute("INSERT INTO mesh_settings (id) VALUES (1)")

    op.create_table(
        "meshes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("mesh_uid", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("owner_key", sa.String(length=64), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("mesh_uid", name="uq_meshes_mesh_uid"),
    )

    op.create_table(
        "mesh_members",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("public_key", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=64), nullable=True),
        sa.Column("is_admin", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("host", sa.String(length=64), nullable=True),
        sa.Column("port", sa.Integer(), nullable=True),
        sa.Column("address_seq", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("added_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("mesh_id", "public_key", name="uq_mesh_members_key"),
    )

    op.create_table(
        "mesh_invites",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("max_uses", sa.Integer(), server_default="1", nullable=False),
        sa.Column("uses", sa.Integer(), server_default="0", nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("token_hash", name="uq_mesh_invites_token_hash"),
    )

    # A mesh joined from an invite but not yet confirmed by an admin. The row holds the invite
    # secret and the peers to try, and is deleted once this instance's member.add arrives.
    op.create_table(
        "mesh_join_requests",
        sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("token", sa.Text(), nullable=False),
        sa.Column("peers", JSONB(), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
    )

    op.create_table(
        "mesh_records",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("record_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("signature", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("received_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("mesh_id", "record_id", name="uq_mesh_records_record"),
    )
    op.create_index("idx_mesh_records_author", "mesh_records", ["mesh_id", "author_key", "kind"])
    op.create_index("idx_mesh_records_expires", "mesh_records", ["expires_at"])

    op.create_table(
        "mesh_activity",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="SET NULL"), nullable=True),
        sa.Column("event", sa.String(length=20), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=True),
        sa.Column("peer_key", sa.String(length=64), nullable=True),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "event IN ('sent', 'received', 'kept_private', 'rejected', 'system')", name="ck_mesh_activity_event"
        ),
    )
    op.create_index("idx_mesh_activity_created", "mesh_activity", ["created_at"])

    op.create_table(
        "indexer_sharing",
        sa.Column("indexer", sa.String(length=100), primary_key=True),
        sa.Column("share", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
    )

    op.add_column("releases", sa.Column("mesh_source", sa.String(length=50), nullable=True))
    op.add_column(
        "releases", sa.Column("private_torrent", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )
    # Built-in indexers are public sites and share by default. Every indexer an
    # administrator added starts unshared, private or not.
    op.execute("UPDATE releases SET mesh_source = indexer WHERE indexer NOT IN (SELECT name FROM custom_indexers)")


def downgrade() -> None:
    op.drop_column("releases", "private_torrent")
    op.drop_column("releases", "mesh_source")
    op.drop_table("indexer_sharing")
    op.drop_index("idx_mesh_activity_created", table_name="mesh_activity")
    op.drop_table("mesh_activity")
    op.drop_index("idx_mesh_records_expires", table_name="mesh_records")
    op.drop_index("idx_mesh_records_author", table_name="mesh_records")
    op.drop_table("mesh_records")
    op.drop_table("mesh_join_requests")
    op.drop_table("mesh_invites")
    op.drop_table("mesh_members")
    op.drop_table("meshes")
    op.drop_table("mesh_settings")
