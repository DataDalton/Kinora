"""push mesh records with LISTEN and NOTIFY, and index what expiry cleanup and the fallback poll read

A trigger on mesh_records sends a notification on the kinora_mesh_records channel with the
new row's id for every insert, whichever process wrote it. PostgreSQL delivers it when the
writing transaction commits, so the mesh node pushes a record the moment it is visible,
whatever order transactions commit in. The node listens on a direct connection, because
PgBouncer runs in transaction mode and cannot hold a LISTEN.

idx_mesh_records_received serves the node's fallback poll, which reads rows by the time
they were received while LISTEN is down and from time to time otherwise.

Expired rows are removed in batches through idx_mesh_records_expires, which already exists.
The three report tables gain an expiry index for the same cleanup. mesh_records is not
partitioned. Its rows are bounded by the per author daily limits and the record lifetimes,
so the table stays in the range where an index range scan deletes expired rows cheaply,
and partitions by expiry would need one per period across the ten year lifetime of
membership records, plus a unique key that includes the expiry.

Revision ID: mesh_transport
Revises: mesh_dead_evidence
Create Date: 2026-11-26
"""

from typing import Sequence, Union

from alembic import op

revision: str = "mesh_transport"
down_revision: Union[str, None] = "mesh_dead_evidence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

REPORT_TABLES = ("mesh_malware_reports", "mesh_dead_reports", "mesh_indexer_reports")


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION mesh_records_notify() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify('kinora_mesh_records', NEW.id::text);
            RETURN NULL;
        END
        $$
        """)
    op.execute("""
        CREATE TRIGGER mesh_records_notify AFTER INSERT ON mesh_records
        FOR EACH ROW EXECUTE FUNCTION mesh_records_notify()
        """)
    op.create_index("idx_mesh_records_received", "mesh_records", ["received_at"])
    for table in REPORT_TABLES:
        op.create_index(f"idx_{table}_expires", table, ["expires_at"])


def downgrade() -> None:
    for table in reversed(REPORT_TABLES):
        op.drop_index(f"idx_{table}_expires", table_name=table)
    op.drop_index("idx_mesh_records_received", table_name="mesh_records")
    op.execute("DROP TRIGGER mesh_records_notify ON mesh_records")
    op.execute("DROP FUNCTION mesh_records_notify()")
