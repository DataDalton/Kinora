"""party queue items for video

Revision ID: party_queue_items_video
Revises: offline_downloads
Create Date: 2026-12-07

A watch party moves from item to item, so its queue holds movies and episodes as well as
songs. party_queue_items gains media_type and media_id, which name every entry. track_id
stays for songs, so deleting a track still removes its entries, and is null for video.
Existing entries are songs and get media_type track with media_id copied from track_id.

viewer_profiles.show_party_reactions keeps whether the profile replays reactions from earlier
parties during playback.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "party_queue_items_video"
down_revision: Union[str, None] = "offline_downloads"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "party_queue_items",
        sa.Column("media_type", sa.String(length=20), nullable=False, server_default="track"),
    )
    op.add_column("party_queue_items", sa.Column("media_id", sa.Integer(), nullable=True))
    op.execute("UPDATE party_queue_items SET media_id = track_id")
    op.alter_column("party_queue_items", "media_id", nullable=False)
    op.alter_column("party_queue_items", "track_id", nullable=True)
    op.create_check_constraint(
        "ck_party_queue_items_media_type",
        "party_queue_items",
        "media_type IN ('movie', 'episode', 'anime_episode', 'track')",
    )
    op.create_check_constraint(
        "ck_party_queue_items_track",
        "party_queue_items",
        "(media_type = 'track') = (track_id IS NOT NULL) AND (track_id IS NULL OR track_id = media_id)",
    )
    op.add_column(
        "viewer_profiles",
        sa.Column("show_party_reactions", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("viewer_profiles", "show_party_reactions")
    # The parent revision holds songs only, so video entries go.
    op.execute("DELETE FROM party_queue_items WHERE media_type <> 'track'")
    op.drop_constraint("ck_party_queue_items_track", "party_queue_items", type_="check")
    op.drop_constraint("ck_party_queue_items_media_type", "party_queue_items", type_="check")
    op.alter_column("party_queue_items", "track_id", nullable=False)
    op.drop_column("party_queue_items", "media_id")
    op.drop_column("party_queue_items", "media_type")
