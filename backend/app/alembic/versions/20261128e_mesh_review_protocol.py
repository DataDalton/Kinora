"""protocol majors, epoch report keys and UTC timestamp defaults

- mesh_members gains peer_major and peer_major_at, the other protocol major a member's hello
  named or refused with, and when, see app.services.mesh.versions
- mesh_global_epoch_keys holds the weekly report keys that sign this instance's own global
  records, see app.services.mesh.globalrecords. The private half is Fernet-encrypted like the
  mesh key and wiped once its epoch ends, and the row goes once every record it signed expired
- every timestamp column of a mesh table that defaults to now() defaults to the current UTC
  time instead, so a row written under a session TimeZone other than UTC holds UTC like the
  rest of the mesh code writes. Downgrade sets those columns back to now()

Revision ID: mesh_review_protocol
Revises: mesh_review_use
Create Date: 2026-11-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "mesh_review_protocol"
down_revision: Union[str, None] = "mesh_review_use"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UTC_DEFAULT = "timezone('UTC'::text, now())"

# The timestamp columns of mesh tables whose default is the given expression.
_COLUMNS_WITH_DEFAULT = """
    SELECT c.table_name, c.column_name FROM information_schema.columns c
    JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name
    WHERE c.table_schema = current_schema() AND left(c.table_name, 4) = 'mesh'
      AND t.table_type = 'BASE TABLE' AND c.data_type = 'timestamp without time zone'
      AND c.column_default = :expression
    ORDER BY c.table_name, c.column_name
"""


def _setDefaults(fromExpression: str, toExpression: str) -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.text(_COLUMNS_WITH_DEFAULT), {"expression": fromExpression}).fetchall()
    for table, column in rows:
        op.execute(f'ALTER TABLE "{table}" ALTER COLUMN "{column}" SET DEFAULT {toExpression}')


def upgrade() -> None:
    op.add_column("mesh_members", sa.Column("peer_major", sa.Integer(), nullable=True))
    op.add_column("mesh_members", sa.Column("peer_major_at", sa.DateTime(), nullable=True))
    op.create_table(
        "mesh_global_epoch_keys",
        sa.Column("epoch", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("public_key", sa.String(64), nullable=False, unique=True),
        sa.Column("private_key", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text(UTC_DEFAULT)),
        sa.Column("keep_until", sa.DateTime(), nullable=False),
    )
    _setDefaults("now()", UTC_DEFAULT)


def downgrade() -> None:
    _setDefaults(UTC_DEFAULT, "now()")
    op.drop_table("mesh_global_epoch_keys")
    op.drop_column("mesh_members", "peer_major_at")
    op.drop_column("mesh_members", "peer_major")
