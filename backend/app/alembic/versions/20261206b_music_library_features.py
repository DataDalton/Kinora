"""music library features

Revision ID: music_library_features
Revises: watch_parties
Create Date: 2026-12-06

Playlists of a viewer profile with their tracks and the users they are shared with. A
playlist is private to its profile, shared for others to listen to, or collaborative so
others may change its tracks. A smart playlist stores rules instead of tracks.

music_ratings holds the likes and 1 to 5 ratings a profile gave tracks and albums. Triggers
remove them with the track or album.

track_analysis holds what the background analysis measured in a track's file: loudness and
ReplayGain values from ffmpeg's ebur128 filter, and tempo, key, energy, danceability and the
moods derived from them. album_loudness holds the album's ReplayGain values over its analyzed
tracks. viewer_profiles.replay_gain_mode picks off, track or album gain in the players.

soundtrack_links ties an album to the movie or show it is the soundtrack of. A link someone
removed stays as a rejected row, so the automatic matching does not add it again.

party_queue_items is the shared song queue of a watch party played as a music party, and
party_queue_settings says whether the host approves each song first.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

revision: str = "music_library_features"
down_revision: Union[str, None] = "watch_parties"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _timestamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.create_table(
        "playlists",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("viewer_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("kind", sa.String(length=10), nullable=False, server_default="manual"),
        sa.Column("visibility", sa.String(length=16), nullable=False, server_default="private"),
        sa.Column("rules", JSONB(), nullable=True),
        sa.Column("sort", sa.String(length=20), nullable=True),
        sa.Column("track_limit", sa.Integer(), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint("kind IN ('manual', 'smart')", name="ck_playlists_kind"),
        sa.CheckConstraint("visibility IN ('private', 'shared', 'collaborative')", name="ck_playlists_visibility"),
        sa.CheckConstraint("kind = 'manual' OR rules IS NOT NULL", name="ck_playlists_smart_rules"),
    )
    op.create_index("ix_playlists_profile", "playlists", ["profile_id", "updated_at"])
    op.create_index(
        "ix_playlists_visible", "playlists", ["visibility"], postgresql_where=sa.text("visibility <> 'private'")
    )

    op.create_table(
        "playlist_shares",
        sa.Column("playlist_id", sa.Integer(), sa.ForeignKey("playlists.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.PrimaryKeyConstraint("playlist_id", "user_id", name="pk_playlist_shares"),
    )
    op.create_index("ix_playlist_shares_user", "playlist_shares", ["user_id"])

    op.create_table(
        "playlist_tracks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("playlist_id", sa.Integer(), sa.ForeignKey("playlists.id", ondelete="CASCADE"), nullable=False),
        sa.Column("track_id", sa.Integer(), sa.ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("added_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        _timestamp("added_at"),
    )
    op.create_index("ix_playlist_tracks_order", "playlist_tracks", ["playlist_id", "position"])
    op.create_index("ix_playlist_tracks_track", "playlist_tracks", ["track_id"])

    op.create_table(
        "music_ratings",
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("viewer_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("media_type", sa.String(length=5), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("liked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("rating", sa.SmallInteger(), nullable=True),
        sa.Column("liked_at", sa.DateTime(timezone=True), nullable=True),
        _timestamp("updated_at"),
        sa.PrimaryKeyConstraint("profile_id", "media_type", "media_id", name="pk_music_ratings"),
        sa.CheckConstraint("media_type IN ('track', 'album')", name="ck_music_ratings_media_type"),
        sa.CheckConstraint("rating IS NULL OR rating BETWEEN 1 AND 5", name="ck_music_ratings_rating"),
    )
    op.create_index("ix_music_ratings_item", "music_ratings", ["media_type", "media_id"])
    op.execute("""
        CREATE FUNCTION music_ratings_forget() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            DELETE FROM music_ratings WHERE media_type = TG_ARGV[0] AND media_id = OLD.id;
            RETURN OLD;
        END
        $$
        """)
    op.execute(
        "CREATE TRIGGER tracks_forget_ratings AFTER DELETE ON tracks "
        "FOR EACH ROW EXECUTE FUNCTION music_ratings_forget('track')"
    )
    op.execute(
        "CREATE TRIGGER albums_forget_ratings AFTER DELETE ON albums "
        "FOR EACH ROW EXECUTE FUNCTION music_ratings_forget('album')"
    )

    op.create_table(
        "track_analysis",
        sa.Column(
            "track_id", sa.Integer(), sa.ForeignKey("tracks.id", ondelete="CASCADE"), primary_key=True, nullable=False
        ),
        sa.Column("file_path", sa.String(length=1000), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("loudness", sa.Float(), nullable=True),
        sa.Column("loudness_range", sa.Float(), nullable=True),
        sa.Column("true_peak", sa.Float(), nullable=True),
        sa.Column("track_gain", sa.Float(), nullable=True),
        sa.Column("track_peak", sa.Float(), nullable=True),
        sa.Column("tempo", sa.Float(), nullable=True),
        sa.Column("musical_key", sa.SmallInteger(), nullable=True),
        sa.Column("key_mode", sa.String(length=5), nullable=True),
        sa.Column("key_confidence", sa.Float(), nullable=True),
        sa.Column("energy", sa.Float(), nullable=True),
        sa.Column("danceability", sa.Float(), nullable=True),
        sa.Column("moods", ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column("loudness_version", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("features_version", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("attempts", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=True),
        _timestamp("analyzed_at"),
        sa.CheckConstraint("musical_key IS NULL OR musical_key BETWEEN 0 AND 11", name="ck_track_analysis_key"),
        sa.CheckConstraint("key_mode IS NULL OR key_mode IN ('major', 'minor')", name="ck_track_analysis_mode"),
    )
    op.create_index("ix_track_analysis_moods", "track_analysis", ["moods"], postgresql_using="gin")
    op.create_index("ix_track_analysis_tempo", "track_analysis", ["tempo"])

    op.create_table(
        "album_loudness",
        sa.Column(
            "album_id", sa.Integer(), sa.ForeignKey("albums.id", ondelete="CASCADE"), primary_key=True, nullable=False
        ),
        sa.Column("loudness", sa.Float(), nullable=False),
        sa.Column("album_gain", sa.Float(), nullable=False),
        sa.Column("album_peak", sa.Float(), nullable=True),
        sa.Column("track_count", sa.Integer(), nullable=False),
        _timestamp("updated_at"),
    )

    op.add_column(
        "viewer_profiles",
        sa.Column("replay_gain_mode", sa.String(length=8), nullable=False, server_default="track"),
    )
    op.create_check_constraint(
        "ck_viewer_profiles_replay_gain_mode", "viewer_profiles", "replay_gain_mode IN ('off', 'track', 'album')"
    )

    op.create_table(
        "soundtrack_links",
        sa.Column("album_id", sa.Integer(), sa.ForeignKey("albums.id", ondelete="CASCADE"), nullable=False),
        sa.Column("media_type", sa.String(length=10), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("rejected", sa.Boolean(), nullable=False, server_default=sa.false()),
        _timestamp("created_at"),
        sa.PrimaryKeyConstraint("album_id", "media_type", "media_id", name="pk_soundtrack_links"),
        sa.CheckConstraint("media_type IN ('movie', 'show')", name="ck_soundtrack_links_media_type"),
        sa.CheckConstraint("source IN ('title', 'manual')", name="ck_soundtrack_links_source"),
    )
    op.create_index("ix_soundtrack_links_title", "soundtrack_links", ["media_type", "media_id"])
    op.execute("""
        CREATE FUNCTION soundtrack_links_forget() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            DELETE FROM soundtrack_links WHERE media_type = TG_ARGV[0] AND media_id = OLD.id;
            RETURN OLD;
        END
        $$
        """)
    op.execute(
        "CREATE TRIGGER movies_forget_soundtracks AFTER DELETE ON movies "
        "FOR EACH ROW EXECUTE FUNCTION soundtrack_links_forget('movie')"
    )
    op.execute(
        "CREATE TRIGGER shows_forget_soundtracks AFTER DELETE ON shows "
        "FOR EACH ROW EXECUTE FUNCTION soundtrack_links_forget('show')"
    )

    op.create_table(
        "party_queue_settings",
        sa.Column(
            "party_id",
            sa.Integer(),
            sa.ForeignKey("watch_parties.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("approval_required", sa.Boolean(), nullable=False, server_default=sa.false()),
        _timestamp("updated_at"),
    )
    op.create_table(
        "party_queue_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("party_id", sa.Integer(), sa.ForeignKey("watch_parties.id", ondelete="CASCADE"), nullable=False),
        sa.Column("track_id", sa.Integer(), sa.ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "member_id", sa.Integer(), sa.ForeignKey("watch_party_members.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("added_by_name", sa.String(length=40), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False, server_default="queued"),
        sa.Column("position", sa.Integer(), nullable=False),
        _timestamp("created_at"),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'queued', 'playing', 'played', 'rejected')", name="ck_party_queue_items_status"
        ),
    )
    op.create_index("ix_party_queue_items_party", "party_queue_items", ["party_id", "status", "position"])


def downgrade() -> None:
    op.drop_index("ix_party_queue_items_party", table_name="party_queue_items")
    op.drop_table("party_queue_items")
    op.drop_table("party_queue_settings")
    op.execute("DROP TRIGGER IF EXISTS shows_forget_soundtracks ON shows")
    op.execute("DROP TRIGGER IF EXISTS movies_forget_soundtracks ON movies")
    op.execute("DROP FUNCTION IF EXISTS soundtrack_links_forget()")
    op.drop_index("ix_soundtrack_links_title", table_name="soundtrack_links")
    op.drop_table("soundtrack_links")
    op.drop_constraint("ck_viewer_profiles_replay_gain_mode", "viewer_profiles", type_="check")
    op.drop_column("viewer_profiles", "replay_gain_mode")
    op.drop_table("album_loudness")
    op.drop_index("ix_track_analysis_tempo", table_name="track_analysis")
    op.drop_index("ix_track_analysis_moods", table_name="track_analysis")
    op.drop_table("track_analysis")
    op.execute("DROP TRIGGER IF EXISTS albums_forget_ratings ON albums")
    op.execute("DROP TRIGGER IF EXISTS tracks_forget_ratings ON tracks")
    op.execute("DROP FUNCTION IF EXISTS music_ratings_forget()")
    op.drop_index("ix_music_ratings_item", table_name="music_ratings")
    op.drop_table("music_ratings")
    op.drop_index("ix_playlist_tracks_track", table_name="playlist_tracks")
    op.drop_index("ix_playlist_tracks_order", table_name="playlist_tracks")
    op.drop_table("playlist_tracks")
    op.drop_index("ix_playlist_shares_user", table_name="playlist_shares")
    op.drop_table("playlist_shares")
    op.drop_index("ix_playlists_visible", table_name="playlists")
    op.drop_index("ix_playlists_profile", table_name="playlists")
    op.drop_table("playlists")
