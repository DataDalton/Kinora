"""private mesh standing, limits and inbound budgets

mesh_key_revocations keeps a key.revoke that a key signed when this instance rotated away from
it, one per mesh, unpublished until the user ends the old key. It outlives the retired private
key, so an old key that leaks later can still be ended.

mesh_author_bytes holds each author's total of stored record bytes across all meshes. Statement
triggers on mesh_records add the bytes of inserted rows and take away those of deleted rows,
expired cleanup and cascades from a deleted mesh included, so the per author storage limit is
checked with one row read. This instance's own key is left out. Its records are its own, and
counting them would make every process that writes them wait on one row lock.

idx_mesh_records_author_arrival serves the daily limits, which count an author's records of
one kind by arrival time.

Revision ID: mesh_review_private
Revises: mesh_caps_unlimited
Create Date: 2026-11-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "mesh_review_private"
down_revision: Union[str, None] = "mesh_caps_unlimited"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mesh_key_revocations",
        sa.Column("mesh_id", sa.Integer(), sa.ForeignKey("meshes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("public_key", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("signature", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("mesh_id", "public_key"),
    )
    op.create_table(
        "mesh_author_bytes",
        sa.Column("author_key", sa.String(length=64), primary_key=True),
        sa.Column("bytes", sa.BigInteger(), nullable=False),
    )
    op.execute("""
        INSERT INTO mesh_author_bytes (author_key, bytes)
        SELECT author_key, SUM(octet_length(payload)) FROM mesh_records
        WHERE author_key IS DISTINCT FROM (SELECT public_key FROM mesh_settings WHERE id = 1)
        GROUP BY author_key
        """)
    op.execute("""
        CREATE FUNCTION mesh_author_bytes_added() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO mesh_author_bytes (author_key, bytes)
            SELECT author_key, SUM(octet_length(payload)) FROM added
            WHERE author_key IS DISTINCT FROM (SELECT public_key FROM mesh_settings WHERE id = 1)
            GROUP BY author_key ORDER BY author_key
            ON CONFLICT (author_key) DO UPDATE SET bytes = mesh_author_bytes.bytes + EXCLUDED.bytes;
            RETURN NULL;
        END;
        $$
        """)
    op.execute("""
        CREATE FUNCTION mesh_author_bytes_removed() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE mesh_author_bytes b SET bytes = GREATEST(0, b.bytes - g.bytes)
            FROM (SELECT author_key, SUM(octet_length(payload)) AS bytes FROM gone GROUP BY author_key) g
            WHERE b.author_key = g.author_key;
            DELETE FROM mesh_author_bytes WHERE bytes = 0 AND author_key IN (SELECT author_key FROM gone);
            RETURN NULL;
        END;
        $$
        """)
    op.execute("""
        CREATE TRIGGER mesh_author_bytes_added AFTER INSERT ON mesh_records
        REFERENCING NEW TABLE AS added FOR EACH STATEMENT EXECUTE FUNCTION mesh_author_bytes_added()
        """)
    op.execute("""
        CREATE TRIGGER mesh_author_bytes_removed AFTER DELETE ON mesh_records
        REFERENCING OLD TABLE AS gone FOR EACH STATEMENT EXECUTE FUNCTION mesh_author_bytes_removed()
        """)
    op.create_index("idx_mesh_records_author_arrival", "mesh_records", ["author_key", "kind", "received_at"])


def downgrade() -> None:
    op.drop_index("idx_mesh_records_author_arrival", table_name="mesh_records")
    op.execute("DROP TRIGGER mesh_author_bytes_removed ON mesh_records")
    op.execute("DROP TRIGGER mesh_author_bytes_added ON mesh_records")
    op.execute("DROP FUNCTION mesh_author_bytes_removed()")
    op.execute("DROP FUNCTION mesh_author_bytes_added()")
    op.drop_table("mesh_author_bytes")
    op.drop_table("mesh_key_revocations")
