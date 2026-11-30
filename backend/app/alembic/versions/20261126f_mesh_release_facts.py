"""add release facts shared between mesh members, and the tracker seeder refresh

mesh_settings gains three switches, all on by default and all doing nothing while the mesh
is off:
- share_releases publishes this instance's shareable index as release.bundle records
- use_releases lets searches find releases known only from members, and seeder refresh
  results change the seeders searches show
- refresh_seeders takes part in the tracker seeder refresh of the releases a mesh shares

mesh_release_facts holds one row per mesh, member and torrent, from the newest release
bundle that member published about it, including this instance's own. Removing a member or
leaving a mesh removes its rows.

releases gains the columns for rows made from those facts. A row known only from the mesh
has mesh_origin_key set to the member whose fact it shows, mesh_origin_site to the site that
member named, mesh_origin_mesh to the mesh, and mesh_origin_members to how many members
listed it. Its mesh_source stays empty, so it is never shared as this instance's own. The
partial index finds these rows for cleanup.

tracker_seeders, tracker_leechers and tracker_seen_at hold the newest seeder refresh result
for any row, from this instance or a member, kept apart from what the row's sources listed.
tracker_checked_at is when this instance last asked the trackers about it.

idx_releases_first_seen serves the mesh node's look for releases indexed since its last
push, which go out in small bundles shortly after.

Revision ID: mesh_release_facts
Revises: mesh_trust
Create Date: 2026-11-26
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "mesh_release_facts"
down_revision: Union[str, None] = "mesh_trust"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SWITCHES = ("share_releases", "use_releases", "refresh_seeders")
RELEASE_COLUMNS = (
    ("mesh_origin_key", sa.String(length=64)),
    ("mesh_origin_site", sa.String(length=50)),
    ("mesh_origin_mesh", sa.Integer()),
    ("mesh_origin_members", sa.Integer()),
    ("tracker_seeders", sa.Integer()),
    ("tracker_leechers", sa.Integer()),
    ("tracker_seen_at", sa.DateTime()),
    ("tracker_checked_at", sa.DateTime()),
)


def upgrade() -> None:
    for column in SWITCHES:
        op.add_column("mesh_settings", sa.Column(column, sa.Boolean(), server_default=sa.text("true"), nullable=False))

    op.create_table(
        "mesh_release_facts",
        sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("author_key", sa.String(length=64), nullable=False),
        sa.Column("info_hash", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=1000), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=True),
        sa.Column("site", sa.String(length=50), nullable=False),
        sa.Column("seeders", sa.Integer(), nullable=False),
        sa.Column("leechers", sa.Integer(), nullable=False),
        sa.Column("seen_at", sa.DateTime(), nullable=False),
        # created and seq of the bundle the row came from, so an older bundle never replaces it
        sa.Column("record_created_at", sa.DateTime(), nullable=False),
        sa.Column("record_seq", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("mesh_id", "author_key", "info_hash", name="pk_mesh_release_facts"),
    )
    op.create_index("idx_mesh_release_facts_hash", "mesh_release_facts", ["info_hash"])
    op.create_index("idx_mesh_release_facts_expires", "mesh_release_facts", ["expires_at"])

    for name, kind in RELEASE_COLUMNS:
        op.add_column("releases", sa.Column(name, kind, nullable=True))
    op.create_index(
        "idx_releases_mesh_origin",
        "releases",
        ["mesh_origin_key"],
        postgresql_where=sa.text("mesh_origin_key IS NOT NULL"),
    )
    op.create_index("idx_releases_first_seen", "releases", ["first_seen_at"])


def downgrade() -> None:
    # Rows known only from the mesh go with the columns that mark them.
    op.execute("DELETE FROM releases WHERE mesh_origin_key IS NOT NULL")
    op.drop_index("idx_releases_first_seen", table_name="releases")
    op.drop_index("idx_releases_mesh_origin", table_name="releases")
    for name, _kind in reversed(RELEASE_COLUMNS):
        op.drop_column("releases", name)
    op.drop_index("idx_mesh_release_facts_expires", table_name="mesh_release_facts")
    op.drop_index("idx_mesh_release_facts_hash", table_name="mesh_release_facts")
    op.drop_table("mesh_release_facts")
    for column in reversed(SWITCHES):
        op.drop_column("mesh_settings", column)
