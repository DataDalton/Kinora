"""global mesh storage, quotas and record placement

Records of the global mesh are held by the k nodes nearest each record's own key position, so
the fixed 4096 shards go:
- mesh_global_records loses the shard column, its range check and the (shard, item_key) index.
  item_key starts with the record's key position, so an index on item_key alone serves key
  interval reads
- mesh_global_records gains weight, the key weight the record counts with, and charged_key, the
  key that relayed the record when it was not its author. Rows held before this revision count
  with the lowest weight
- idx_mesh_global_records_evict serves dropping the lightest held records, and
  idx_mesh_global_records_own serves reading this instance's own records
- mesh_global_store_usage keeps the bytes and records held for others by scope, in all, per
  author, per relaying key and per 16-bit block of key positions, each in all and for records
  below the young weight, so a batch of incoming records checks its limits without a sum over
  the table. It is filled from the rows already held

Downgrade brings the shard column back from the first three hex digits of item_key.

Revision ID: mesh_review_global
Revises: mesh_review_private
Create Date: 2026-11-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "mesh_review_global"
down_revision: Union[str, None] = "mesh_review_private"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The same values as quota.KEY_MIN_WEIGHT and quota.YOUNG_WEIGHT, and the hex digits of
# keyspace.STORE_RANGE_BITS, fixed here so the revision never changes with the code.
MIN_WEIGHT = 0.05
YOUNG_WEIGHT = 0.5
RANGE_DIGITS = 4


def upgrade() -> None:
    op.drop_constraint("ck_mesh_global_records_shard", "mesh_global_records", type_="check")
    op.drop_index("idx_mesh_global_records_item", table_name="mesh_global_records")
    op.drop_column("mesh_global_records", "shard")
    op.create_index("idx_mesh_global_records_item", "mesh_global_records", ["item_key"])
    op.add_column(
        "mesh_global_records",
        sa.Column("weight", sa.Float(), server_default=sa.text(str(MIN_WEIGHT)), nullable=False),
    )
    op.add_column("mesh_global_records", sa.Column("charged_key", sa.String(length=64), nullable=True))
    op.create_index(
        "idx_mesh_global_records_evict",
        "mesh_global_records",
        ["weight", "received_at"],
        postgresql_where=sa.text("NOT own"),
    )
    op.create_index(
        "idx_mesh_global_records_own",
        "mesh_global_records",
        ["pushed_at", "id"],
        postgresql_where=sa.text("own"),
    )
    op.create_table(
        "mesh_global_store_usage",
        sa.Column("scope", sa.String(length=8), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("bytes", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("records", sa.Integer(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("scope", "name", name="pk_mesh_global_store_usage"),
    )
    op.execute(f"""
        INSERT INTO mesh_global_store_usage (scope, name, bytes, records)
        SELECT scope, name, SUM(size), COUNT(*) FROM (
            SELECT 'total' AS scope, '' AS name, size FROM mesh_global_records WHERE NOT own
            UNION ALL SELECT 'author', author_key, size FROM mesh_global_records WHERE NOT own
            UNION ALL SELECT 'range', substr(item_key, 1, {RANGE_DIGITS}), size FROM mesh_global_records WHERE NOT own
            UNION ALL SELECT 'young', '', size FROM mesh_global_records WHERE NOT own AND weight < {YOUNG_WEIGHT}
            UNION ALL SELECT 'yrange', substr(item_key, 1, {RANGE_DIGITS}), size FROM mesh_global_records
                WHERE NOT own AND weight < {YOUNG_WEIGHT}
        ) held
        GROUP BY scope, name
        """)


def downgrade() -> None:
    op.drop_table("mesh_global_store_usage")
    op.drop_index("idx_mesh_global_records_own", table_name="mesh_global_records")
    op.drop_index("idx_mesh_global_records_evict", table_name="mesh_global_records")
    op.drop_column("mesh_global_records", "charged_key")
    op.drop_column("mesh_global_records", "weight")
    op.drop_index("idx_mesh_global_records_item", table_name="mesh_global_records")
    op.add_column("mesh_global_records", sa.Column("shard", sa.Integer(), nullable=True))
    op.execute("UPDATE mesh_global_records SET shard = ('x' || substr(item_key, 1, 3))::bit(12)::int")
    op.alter_column("mesh_global_records", "shard", nullable=False)
    op.create_check_constraint("ck_mesh_global_records_shard", "mesh_global_records", "shard BETWEEN 0 AND 4095")
    op.create_index("idx_mesh_global_records_item", "mesh_global_records", ["shard", "item_key"])
