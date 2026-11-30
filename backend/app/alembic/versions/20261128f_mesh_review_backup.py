"""one backup for the mesh key and settings

Revision ID: mesh_review_backup
Revises: mesh_review_protocol
Create Date: 2026-11-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "mesh_review_backup"
down_revision: Union[str, None] = "mesh_review_protocol"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
