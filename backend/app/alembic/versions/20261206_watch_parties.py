"""watch parties

Revision ID: watch_parties
Revises: show_preferences
Create Date: 2026-12-06

A watch party is one host playing one item with other people in step. watch_parties holds the
item, the host's guest rules and the party's lifetime. watch_party_members lists the host,
members with accounts and guests without accounts. A guest is known by the SHA-256 hash of
the random token the guest page holds. watch_party_messages keeps the chat,
watch_party_reactions keeps reactions with the item and position they belong to, so a later
viewer can replay them, and watch_party_joins logs every join attempt with its outcome.

The new permission playback.party_host goes to every group that can play a library, so
existing accounts can start parties like accounts in the new system groups.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "watch_parties"
down_revision: Union[str, None] = "show_preferences"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PARTY_HOST_PERMISSION = "playback.party_host"
ADMIN_PERMISSION = "system.admin"
LIBRARY_PREFIXES = ("movies", "shows", "anime", "music")


def playingPermissions() -> list:
    """Stored permissions at this revision that let a group play a library. Managing implies playing."""
    return [f"{prefix}.{action}" for prefix in LIBRARY_PREFIXES for action in ("play", "manage")]


def upgrade() -> None:
    op.create_table(
        "watch_parties",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("host_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "host_profile_id",
            sa.Integer(),
            sa.ForeignKey("viewer_profiles.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("media_type", sa.String(length=20), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("invite_nonce", sa.String(length=64), nullable=False),
        sa.Column("allow_guests", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("guest_control", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("guest_max_quality", sa.String(length=10), nullable=True),
        sa.Column("max_guests", sa.Integer(), nullable=False, server_default="8"),
        sa.Column("locked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("pin_hash", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("end_reason", sa.String(length=20), nullable=True),
        sa.CheckConstraint("media_type IN ('movie', 'episode', 'anime_episode', 'track')", name="media_type"),
        sa.CheckConstraint("max_guests BETWEEN 0 AND 50", name="max_guests"),
    )
    op.create_index(
        "idx_watch_parties_active",
        "watch_parties",
        ["created_at"],
        postgresql_where=sa.text("ended_at IS NULL"),
    )
    op.create_index("idx_watch_parties_host", "watch_parties", ["host_user_id"])

    op.create_table(
        "watch_party_members",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("party_id", sa.Integer(), sa.ForeignKey("watch_parties.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("display_name", sa.String(length=40), nullable=False),
        sa.Column("guest_token_hash", sa.String(length=64), nullable=True),
        sa.Column("invited", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("client_address", sa.String(length=64), nullable=True),
        sa.CheckConstraint("kind IN ('host', 'member', 'guest')", name="kind"),
        sa.CheckConstraint(
            "(kind = 'guest') = (user_id IS NULL AND guest_token_hash IS NOT NULL)",
            name="identity",
        ),
        sa.UniqueConstraint("guest_token_hash", name="uq_watch_party_members_guest_token"),
    )
    op.create_index(
        "uq_watch_party_members_user",
        "watch_party_members",
        ["party_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )
    op.create_index("idx_watch_party_members_user", "watch_party_members", ["user_id"])

    op.create_table(
        "watch_party_messages",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("party_id", sa.Integer(), sa.ForeignKey("watch_parties.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "member_id",
            sa.Integer(),
            sa.ForeignKey("watch_party_members.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("body", sa.String(length=500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("idx_watch_party_messages_party", "watch_party_messages", ["party_id", "id"])

    op.create_table(
        "watch_party_reactions",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("party_id", sa.Integer(), sa.ForeignKey("watch_parties.id", ondelete="SET NULL"), nullable=True),
        sa.Column(
            "member_id",
            sa.Integer(),
            sa.ForeignKey("watch_party_members.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("media_type", sa.String(length=20), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("position_seconds", sa.Float(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "idx_watch_party_reactions_item",
        "watch_party_reactions",
        ["media_type", "media_id", "position_seconds"],
    )

    op.create_table(
        "watch_party_joins",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("party_id", sa.Integer(), sa.ForeignKey("watch_parties.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "member_id",
            sa.Integer(),
            sa.ForeignKey("watch_party_members.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("display_name", sa.String(length=40), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("client_address", sa.String(length=64), nullable=True),
        sa.Column("outcome", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("idx_watch_party_joins_party", "watch_party_joins", ["party_id", "created_at"])

    op.get_bind().execute(
        sa.text("""
            INSERT INTO permission_group_permissions (group_id, permission_name)
            SELECT DISTINCT pgp.group_id, :host FROM permission_group_permissions pgp
            WHERE pgp.permission_name = ANY(:playing)
              AND NOT EXISTS (
                  SELECT 1 FROM permission_group_permissions admin
                  WHERE admin.group_id = pgp.group_id AND admin.permission_name = :admin
              )
            ON CONFLICT DO NOTHING
            """),
        {"host": PARTY_HOST_PERMISSION, "playing": playingPermissions(), "admin": ADMIN_PERMISSION},
    )


def downgrade() -> None:
    # The code at the parent revision does not define this permission and would refuse a group holding it.
    op.get_bind().execute(
        sa.text("DELETE FROM permission_group_permissions WHERE permission_name = :host"),
        {"host": PARTY_HOST_PERMISSION},
    )
    op.drop_index("idx_watch_party_joins_party", table_name="watch_party_joins")
    op.drop_table("watch_party_joins")
    op.drop_index("idx_watch_party_reactions_item", table_name="watch_party_reactions")
    op.drop_table("watch_party_reactions")
    op.drop_index("idx_watch_party_messages_party", table_name="watch_party_messages")
    op.drop_table("watch_party_messages")
    op.drop_index("idx_watch_party_members_user", table_name="watch_party_members")
    op.drop_index("uq_watch_party_members_user", table_name="watch_party_members")
    op.drop_table("watch_party_members")
    op.drop_index("idx_watch_parties_host", table_name="watch_parties")
    op.drop_index("idx_watch_parties_active", table_name="watch_parties")
    op.drop_table("watch_parties")
