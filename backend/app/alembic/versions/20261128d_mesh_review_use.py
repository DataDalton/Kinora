"""report weights, seed help scope and query indexes

- mesh_global_reports.weight and mesh_global_search.weight keep the author key's weight as the
  mesh node saw it when the record arrived, its age times its trust. Rows already stored get the
  least weight a key can have, so they count only once newer copies arrive with a real weight
- mesh_settings.seed_help_scope chooses what seed help does for a member. present only resumes
  torrents still in qBittorrent, library also re-adds releases from the library
- mesh_settings.own_torrents_at holds when the peers task last wrote the own torrent snapshot,
  so the snapshot rows change only when a torrent's state does
- idx_download_history_mesh_hash indexes LOWER(COALESCE(info_hash, torrent_hash)), the hash
  every mesh lookup of the download history matches on
- idx_mesh_release_facts_mesh_hash serves the seeder refresh, which reads the facts of one
  mesh in one hash range
- a trigger on mesh_global_lookups sends a NOTIFY on mesh_global_lookup_done with the hash once
  a lookup's done_at is set, so automatic selection waits for it without polling

Revision ID: mesh_review_use
Revises: mesh_review_global
Create Date: 2026-11-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "mesh_review_use"
down_revision: Union[str, None] = "mesh_review_global"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# quota.KEY_MIN_WEIGHT, the weight of a key the node never saw before.
LEAST_WEIGHT = "0.05"

LOOKUP_CHANNEL = "mesh_global_lookup_done"


def upgrade() -> None:
    for table in ("mesh_global_reports", "mesh_global_search"):
        op.add_column(table, sa.Column("weight", sa.Float(), server_default=sa.text(LEAST_WEIGHT), nullable=False))

    op.add_column(
        "mesh_settings",
        sa.Column("seed_help_scope", sa.Text(), server_default=sa.text("'library'"), nullable=False),
    )
    op.create_check_constraint(
        "ck_mesh_settings_seed_help_scope", "mesh_settings", "seed_help_scope IN ('present', 'library')"
    )
    op.add_column("mesh_settings", sa.Column("own_torrents_at", sa.DateTime(), nullable=True))

    op.execute(
        "CREATE INDEX idx_download_history_mesh_hash ON download_history (LOWER(COALESCE(info_hash, torrent_hash)))"
    )
    op.create_index("idx_mesh_release_facts_mesh_hash", "mesh_release_facts", ["mesh_id", "info_hash"])

    op.execute(f"""
        CREATE FUNCTION mesh_global_lookup_done_notify() RETURNS trigger AS $$
        BEGIN
            PERFORM pg_notify('{LOOKUP_CHANNEL}', NEW.info_hash);
            RETURN NULL;
        END
        $$ LANGUAGE plpgsql
        """)
    op.execute("""
        CREATE TRIGGER trg_mesh_global_lookup_done AFTER UPDATE OF done_at ON mesh_global_lookups
        FOR EACH ROW WHEN (NEW.done_at IS NOT NULL AND OLD.done_at IS NULL)
        EXECUTE FUNCTION mesh_global_lookup_done_notify()
        """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_mesh_global_lookup_done ON mesh_global_lookups")
    op.execute("DROP FUNCTION IF EXISTS mesh_global_lookup_done_notify()")
    op.drop_index("idx_mesh_release_facts_mesh_hash", table_name="mesh_release_facts")
    op.drop_index("idx_download_history_mesh_hash", table_name="download_history")
    op.drop_constraint("ck_mesh_settings_seed_help_scope", "mesh_settings", type_="check")
    op.drop_column("mesh_settings", "own_torrents_at")
    op.drop_column("mesh_settings", "seed_help_scope")
    for table in ("mesh_global_search", "mesh_global_reports"):
        op.drop_column(table, "weight")
