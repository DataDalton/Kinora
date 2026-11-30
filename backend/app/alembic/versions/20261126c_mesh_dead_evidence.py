"""record which sources list a release with seeders, for clearing dead torrent reports

A dead report used to be cleared by any indexer listing the release with seeders after the
report, which an indexer serving outdated counts does on every search. Two columns on
releases now hold the evidence that clears one instead.

releases.seed_sources maps each source that currently lists the release with seeders to the
Unix time its current run of such listings began. A source that lists the release with no
seeders is removed, so its next listing with seeders starts a new run. A dead report is
cleared only by a source whose run began after the report, which leaves out every source
that was already showing seeders before it.

releases.scrape_seeded_at is the last time this instance's own tracker scrape found
seeders for the torrent.

Existing releases with seeders start with their first indexer and first seen time, the only
source information kept before this revision.

Revision ID: mesh_dead_evidence
Revises: mesh_safety
Create Date: 2026-11-26
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "mesh_dead_evidence"
down_revision: Union[str, None] = "mesh_safety"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("releases", sa.Column("seed_sources", JSONB(), nullable=True))
    op.add_column("releases", sa.Column("scrape_seeded_at", sa.DateTime(), nullable=True))
    op.execute("""
        UPDATE releases SET seed_sources = jsonb_build_object(indexer, EXTRACT(EPOCH FROM first_seen_at)::bigint)
        WHERE info_hash IS NOT NULL AND seeders > 0
        """)


def downgrade() -> None:
    op.drop_column("releases", "scrape_seeded_at")
    op.drop_column("releases", "seed_sources")
