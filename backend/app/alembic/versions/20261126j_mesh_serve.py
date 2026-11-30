"""add mesh peers for downloads, seed help and fairness tracking for the invite meshes

mesh_settings gains the switches, all off by default and doing nothing while the mesh is off:
- serve_mode lets members of invite meshes download from this instance, off or invite. It
  answers their who has questions, publishes the qBittorrent address and a peer.serve record,
  and accepts their requests to raise upload slots
- raise_upload_slots raises a torrent's upload limit and qBittorrent's upload slots while a
  member downloads from this instance, and restores the previous values afterward
- seed_help_mode re-adds a release this instance has in its library and no longer seeds, when a
  member asks for it, off or invite
- seed_help_rare also re-adds one a member is downloading while the swarm has few seeders
- seed_help_max_torrents caps how many re-added torrents exist at once
- seed_help_upload_cap_gb caps what the re-added torrents upload over the rolling window
- seed_help_stop_hours and seed_help_stop_ratio end a re-added torrent's seeding, by pausing
  it, or removing it from qBittorrent without its files when seed_help_stop_action is remove

Each mesh can give serve, seedhelp and raise its own choice in mesh_share_overrides.

What members published:
- mesh_peer_serve holds each member's newest peer.serve record, whether it lets members
  download from it and whether it re-adds releases

What this instance keeps for the mesh node and the peers task:
- mesh_own_torrents is the snapshot of this instance's own torrents the node answers from
- mesh_who_has_queries holds the downloads the node asks members about
- mesh_who_has_answers holds what each member answered, per torrent
- mesh_fetch_out holds the torrents this instance downloads from a member now
- mesh_fetch_in holds the torrents a member said it downloads from this instance now
- mesh_message_quota counts each member key's messages per day
- mesh_fairness holds the bytes uploaded to and downloaded from each member key per day
- mesh_fairness_counters holds the last per-connection counters read from qBittorrent
- mesh_live_transfers holds the member transfers seen in the newest pass
- mesh_upload_raises holds every upload limit and slot value changed for members, with its
  previous value, so it can be restored
- mesh_seed_help holds every re-added torrent and its state

Revision ID: mesh_serve
Revises: mesh_insight
Create Date: 2026-11-26
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "mesh_serve"
down_revision: Union[str, None] = "mesh_insight"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MODES = ("serve_mode", "seed_help_mode")
OVERRIDE_KINDS = ("serve", "seedhelp", "raise")


def _meshForeignKey() -> sa.Column:
    return sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    for column in MODES:
        op.add_column("mesh_settings", sa.Column(column, sa.String(length=16), server_default="off", nullable=False))
        op.create_check_constraint(f"ck_mesh_settings_{column}", "mesh_settings", f"{column} IN ('off', 'invite')")
    op.add_column(
        "mesh_settings", sa.Column("raise_upload_slots", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.add_column(
        "mesh_settings", sa.Column("seed_help_rare", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.add_column(
        "mesh_settings", sa.Column("seed_help_max_torrents", sa.Integer(), server_default="5", nullable=False)
    )
    op.add_column(
        "mesh_settings", sa.Column("seed_help_upload_cap_gb", sa.Integer(), server_default="50", nullable=False)
    )
    op.add_column("mesh_settings", sa.Column("seed_help_stop_hours", sa.Integer(), nullable=True))
    op.add_column("mesh_settings", sa.Column("seed_help_stop_ratio", sa.Float(), nullable=True))
    op.add_column(
        "mesh_settings",
        sa.Column("seed_help_stop_action", sa.String(length=8), server_default="pause", nullable=False),
    )
    op.create_check_constraint(
        "ck_mesh_settings_seed_help_caps",
        "mesh_settings",
        "seed_help_max_torrents BETWEEN 1 AND 100 AND seed_help_upload_cap_gb BETWEEN 1 AND 100000 "
        "AND (seed_help_stop_hours IS NULL OR seed_help_stop_hours BETWEEN 1 AND 8760) "
        "AND (seed_help_stop_ratio IS NULL OR seed_help_stop_ratio BETWEEN 0.1 AND 100) "
        "AND seed_help_stop_action IN ('pause', 'remove')",
    )

    op.create_table(
        "mesh_peer_serve",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("serving", sa.Boolean(), nullable=False),
        sa.Column("reseed", sa.Boolean(), nullable=False),
        sa.Column("record_created_at", sa.DateTime(), nullable=False),
        sa.Column("record_seq", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("mesh_id", "author_key", name="pk_mesh_peer_serve"),
    )

    op.create_table(
        "mesh_own_torrents",
        sa.Column("info_hash", sa.String(length=64), primary_key=True),
        # seeding, downloading, or present for a torrent in any other state
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "mesh_who_has_queries",
        _meshForeignKey(),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("asked_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("mesh_id", "info_hash", name="pk_mesh_who_has_queries"),
    )

    op.create_table(
        "mesh_who_has_answers",
        _meshForeignKey(),
        sa.Column("public_key", sa.String(length=64), nullable=False),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        # seeding, downloading, reseed, or none when the member does not have it
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.Column("answered_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("mesh_id", "public_key", "info_hash", name="pk_mesh_who_has_answers"),
    )
    op.create_index("idx_mesh_who_has_answers_hash", "mesh_who_has_answers", ["info_hash"])

    for table, column in (("mesh_fetch_out", "updated_at"), ("mesh_fetch_in", "received_at")):
        op.create_table(
            table,
            _meshForeignKey(),
            sa.Column("public_key", sa.String(length=64), nullable=False),
            sa.Column("info_hash", sa.String(length=64), nullable=False),
            sa.Column(column, sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.PrimaryKeyConstraint("mesh_id", "public_key", "info_hash", name=f"pk_{table}"),
        )

    op.create_table(
        "mesh_message_quota",
        sa.Column("public_key", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("used", sa.Integer(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("public_key", "kind", "day", name="pk_mesh_message_quota"),
    )

    op.create_table(
        "mesh_fairness",
        sa.Column("public_key", sa.String(length=64), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("up_bytes", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("down_bytes", sa.BigInteger(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("public_key", "day", name="pk_mesh_fairness"),
    )

    op.create_table(
        "mesh_fairness_counters",
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("public_key", sa.String(length=64), nullable=False),
        sa.Column("uploaded", sa.BigInteger(), nullable=False),
        sa.Column("downloaded", sa.BigInteger(), nullable=False),
        sa.Column("seen_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("info_hash", "public_key", name="pk_mesh_fairness_counters"),
    )

    op.create_table(
        "mesh_live_transfers",
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("public_key", sa.String(length=64), nullable=False),
        # up when this instance uploads to the member, down when it downloads from the member
        sa.Column("direction", sa.String(length=4), nullable=False),
        sa.Column("bps", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("info_hash", "public_key", "direction", name="pk_mesh_live_transfers"),
    )

    op.create_table(
        "mesh_upload_raises",
        # prefs for qBittorrent's upload slot preferences, or a torrent's info hash
        sa.Column("subject", sa.String(length=64), primary_key=True),
        sa.Column("previous", JSONB(), nullable=False),
        sa.Column("applied", JSONB(), nullable=False),
        sa.Column("raised_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("needed_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "mesh_seed_help",
        sa.Column("info_hash", sa.String(length=64), primary_key=True),
        sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="SET NULL"), nullable=True),
        sa.Column("requested_by", sa.String(length=64), nullable=True),
        # request when a member asked for it, rare when a member downloads it from a thin swarm
        sa.Column("reason", sa.String(length=12), nullable=False),
        # queued, fetching, checking, seeding, stopped, off, removed or failed
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("save_path", sa.Text(), nullable=True),
        sa.Column("layout", JSONB(), nullable=True),
        sa.Column("size", sa.BigInteger(), nullable=True),
        sa.Column("uploaded_base", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("uploaded", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("requested_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("seeding_at", sa.DateTime(), nullable=True),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("idx_mesh_seed_help_state", "mesh_seed_help", ["state"])


def downgrade() -> None:
    op.drop_index("idx_mesh_seed_help_state", table_name="mesh_seed_help")
    op.drop_table("mesh_seed_help")
    op.drop_table("mesh_upload_raises")
    op.drop_table("mesh_live_transfers")
    op.drop_table("mesh_fairness_counters")
    op.drop_table("mesh_fairness")
    op.drop_table("mesh_message_quota")
    op.drop_table("mesh_fetch_in")
    op.drop_table("mesh_fetch_out")
    op.drop_index("idx_mesh_who_has_answers_hash", table_name="mesh_who_has_answers")
    op.drop_table("mesh_who_has_answers")
    op.drop_table("mesh_who_has_queries")
    op.drop_table("mesh_own_torrents")
    op.drop_table("mesh_peer_serve")
    op.execute(
        "DELETE FROM mesh_share_overrides WHERE kind IN (" + ", ".join(f"'{kind}'" for kind in OVERRIDE_KINDS) + ")"
    )
    op.drop_constraint("ck_mesh_settings_seed_help_caps", "mesh_settings", type_="check")
    for column in (
        "seed_help_stop_action",
        "seed_help_stop_ratio",
        "seed_help_stop_hours",
        "seed_help_upload_cap_gb",
        "seed_help_max_torrents",
        "seed_help_rare",
        "raise_upload_slots",
    ):
        op.drop_column("mesh_settings", column)
    for column in reversed(MODES):
        op.drop_constraint(f"ck_mesh_settings_{column}", "mesh_settings", type_="check")
        op.drop_column("mesh_settings", column)
