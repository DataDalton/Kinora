"""add release convergence, peer intros and download speed through the mesh, and index activity trimming

mesh_settings gains the switches for the new features, all doing nothing while the mesh is off:
- share_confirmations publishes how each download of a release went for the title it was
  downloaded for, off by default since it tells members what this instance imported
- use_confirmations counts the confirmations of other members in searches
- share_speed publishes the average speed and active time of finished downloads, off by default
- use_speed lets equally scored releases that download fast win the tie
- have_mode shares the hashes this instance seeds and downloads, with its qBittorrent address,
  off or invite. Off by default
- peers_mode adds members that have a torrent this instance downloads as peers in qBittorrent,
  off or invite. Off by default

Each mesh can give have and peers its own choice in mesh_share_overrides, like a record kind.

What members published:
- mesh_peer_addresses holds each member's qBittorrent address from its newest peer.address
- mesh_have holds the torrents each member seeds or downloads, from its newest have snapshot
- mesh_release_confirmations holds one outcome per member, torrent and title
- mesh_release_speeds holds one download speed fact per member and torrent

What this instance measured, kept by member key and torrent rather than by mesh:
- mesh_member_speed holds the rolling download speed seen from each member in qBittorrent's
  peer lists, the ping time over the mesh link and the last throughput probe
- mesh_peer_intros holds the members added as peers to each torrent, when they last sent data,
  and whether one stayed silent and is not added again
- mesh_download_samples holds the speed samples of each download in progress, for its speed fact

idx_mesh_activity_event serves trimming the activity log by event and age.

Revision ID: mesh_speed
Revises: mesh_shared_work
Create Date: 2026-11-26
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "mesh_speed"
down_revision: Union[str, None] = "mesh_shared_work"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SWITCHES = (
    ("share_confirmations", "false"),
    ("use_confirmations", "true"),
    ("share_speed", "false"),
    ("use_speed", "true"),
)
MODES = ("have_mode", "peers_mode")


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
    for column in MODES:
        op.add_column("mesh_settings", sa.Column(column, sa.String(length=16), server_default="off", nullable=False))
        op.create_check_constraint(f"ck_mesh_settings_{column}", "mesh_settings", f"{column} IN ('off', 'invite')")

    op.create_table(
        "mesh_peer_addresses",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("host", sa.String(length=64), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False),
        *_recordColumns(),
        sa.PrimaryKeyConstraint("mesh_id", "author_key", name="pk_mesh_peer_addresses"),
    )
    op.create_index("idx_mesh_peer_addresses_host", "mesh_peer_addresses", ["host", "port"])

    op.create_table(
        "mesh_have",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        # seeding or downloading
        sa.Column("state", sa.String(length=12), nullable=False),
        # The snapshot the row came from, so an older snapshot never replaces a newer one.
        sa.Column("snap", sa.BigInteger(), nullable=False),
        sa.Column("part", sa.SmallInteger(), nullable=False),
        *_recordColumns(),
        sa.PrimaryKeyConstraint("mesh_id", "author_key", "info_hash", name="pk_mesh_have"),
    )
    op.create_index("idx_mesh_have_hash", "mesh_have", ["info_hash"])
    op.create_index("idx_mesh_have_expires", "mesh_have", ["expires_at"])

    op.create_table(
        "mesh_release_confirmations",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("media_key", sa.String(length=40), nullable=False),
        sa.Column("season", sa.Integer(), nullable=True),
        sa.Column("episode", sa.Integer(), nullable=True),
        # imported, failed or wrong
        sa.Column("outcome", sa.String(length=12), nullable=False),
        sa.Column("reason", sa.String(length=16), nullable=True),
        *_recordColumns(),
        sa.PrimaryKeyConstraint(
            "mesh_id", "author_key", "info_hash", "media_key", name="pk_mesh_release_confirmations"
        ),
    )
    op.create_index("idx_mesh_release_confirmations_hash", "mesh_release_confirmations", ["info_hash", "media_key"])
    op.create_index("idx_mesh_release_confirmations_expires", "mesh_release_confirmations", ["expires_at"])

    op.create_table(
        "mesh_release_speeds",
        _meshForeignKey(),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("speed", sa.BigInteger(), nullable=False),
        sa.Column("seconds", sa.Integer(), nullable=False),
        *_recordColumns(),
        sa.PrimaryKeyConstraint("mesh_id", "author_key", "info_hash", name="pk_mesh_release_speeds"),
    )
    op.create_index("idx_mesh_release_speeds_hash", "mesh_release_speeds", ["info_hash"])
    op.create_index("idx_mesh_release_speeds_expires", "mesh_release_speeds", ["expires_at"])

    op.create_table(
        "mesh_member_speed",
        sa.Column("public_key", sa.String(length=64), primary_key=True),
        sa.Column("down_bps", sa.Float(), nullable=True),
        sa.Column("down_samples", sa.Integer(), server_default="0", nullable=False),
        sa.Column("down_at", sa.DateTime(), nullable=True),
        sa.Column("ping_ms", sa.Float(), nullable=True),
        sa.Column("ping_at", sa.DateTime(), nullable=True),
        sa.Column("probe_bps", sa.Float(), nullable=True),
        sa.Column("probe_at", sa.DateTime(), nullable=True),
        # The mesh address the last probe ran against, so a new address is probed again.
        sa.Column("probe_host", sa.String(length=64), nullable=True),
        sa.Column("probe_port", sa.Integer(), nullable=True),
        sa.Column("probe_error", sa.String(length=200), nullable=True),
    )

    op.create_table(
        "mesh_peer_intros",
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("public_key", sa.String(length=64), nullable=False),
        sa.Column("added_at", sa.DateTime(), nullable=False),
        sa.Column("last_sent_at", sa.DateTime(), nullable=True),
        sa.Column("silent", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.PrimaryKeyConstraint("info_hash", "public_key", name="pk_mesh_peer_intros"),
    )

    op.create_table(
        "mesh_download_samples",
        sa.Column("info_hash", sa.String(length=64), primary_key=True),
        sa.Column("started_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("active_seconds", sa.Float(), server_default="0", nullable=False),
        sa.Column("speed_sum", sa.Float(), server_default="0", nullable=False),
        sa.Column("samples", sa.Integer(), server_default="0", nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
    )

    op.create_index("idx_mesh_activity_event", "mesh_activity", ["event", "created_at"])


def downgrade() -> None:
    op.drop_index("idx_mesh_activity_event", table_name="mesh_activity")
    op.drop_table("mesh_download_samples")
    op.drop_table("mesh_peer_intros")
    op.drop_table("mesh_member_speed")
    op.drop_index("idx_mesh_release_speeds_expires", table_name="mesh_release_speeds")
    op.drop_index("idx_mesh_release_speeds_hash", table_name="mesh_release_speeds")
    op.drop_table("mesh_release_speeds")
    op.drop_index("idx_mesh_release_confirmations_expires", table_name="mesh_release_confirmations")
    op.drop_index("idx_mesh_release_confirmations_hash", table_name="mesh_release_confirmations")
    op.drop_table("mesh_release_confirmations")
    op.drop_index("idx_mesh_have_expires", table_name="mesh_have")
    op.drop_index("idx_mesh_have_hash", table_name="mesh_have")
    op.drop_table("mesh_have")
    op.drop_index("idx_mesh_peer_addresses_host", table_name="mesh_peer_addresses")
    op.drop_table("mesh_peer_addresses")
    # Per-mesh choices for the modes go with them.
    op.execute("DELETE FROM mesh_share_overrides WHERE kind IN ('have', 'peers', 'release.confirm', 'release.speed')")
    for column in reversed(MODES):
        op.drop_constraint(f"ck_mesh_settings_{column}", "mesh_settings", type_="check")
        op.drop_column("mesh_settings", column)
    for column, _default in reversed(SWITCHES):
        op.drop_column("mesh_settings", column)
