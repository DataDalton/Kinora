"""let the upload caps hold no limit by default and the global disk space go up to 10 GB

- global_store_cap_mb may go up to 10240 MB, widening ck_mesh_settings_global_cap
- seed_help_upload_cap_gb becomes nullable with no default, a null cap is no cap
- global_serve_upload_kib loses its default, a null cap is no upload limit for strangers

A row still holding the old default of either upload cap moves to null. A cap set to any other
value keeps it. Going down fills a null seed help cap with its old default, brings a disk space
over the old bound back to it, and puts both old defaults back.

Revision ID: mesh_caps_unlimited
Revises: mesh_serve_auto
Create Date: 2026-11-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "mesh_caps_unlimited"
down_revision: Union[str, None] = "mesh_serve_auto"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_STORE_MAX_MB = 1024
NEW_STORE_MAX_MB = 10240
STORE_MIN_MB = 16
OLD_SEED_CAP_GB = 50
OLD_UPLOAD_KIB = 512

SEED_CAPS_REST = (
    "AND (seed_help_stop_hours IS NULL OR seed_help_stop_hours BETWEEN 1 AND 8760) "
    "AND (seed_help_stop_ratio IS NULL OR seed_help_stop_ratio BETWEEN 0.1 AND 100) "
    "AND seed_help_stop_action IN ('pause', 'remove')"
)


def _storeCheck(high: int) -> None:
    op.drop_constraint("ck_mesh_settings_global_cap", "mesh_settings", type_="check")
    op.create_check_constraint(
        "ck_mesh_settings_global_cap", "mesh_settings", f"global_store_cap_mb BETWEEN {STORE_MIN_MB} AND {high}"
    )


def _seedCheck(upload: str) -> None:
    op.drop_constraint("ck_mesh_settings_seed_help_caps", "mesh_settings", type_="check")
    op.create_check_constraint(
        "ck_mesh_settings_seed_help_caps",
        "mesh_settings",
        f"seed_help_max_torrents BETWEEN 1 AND 100 AND {upload} {SEED_CAPS_REST}",
    )


def upgrade() -> None:
    _storeCheck(NEW_STORE_MAX_MB)

    op.alter_column("mesh_settings", "seed_help_upload_cap_gb", nullable=True, server_default=None)
    _seedCheck("(seed_help_upload_cap_gb IS NULL OR seed_help_upload_cap_gb BETWEEN 1 AND 100000)")
    op.execute(
        f"UPDATE mesh_settings SET seed_help_upload_cap_gb = NULL WHERE seed_help_upload_cap_gb = {OLD_SEED_CAP_GB}"
    )

    op.alter_column("mesh_settings", "global_serve_upload_kib", server_default=None)
    op.execute(
        f"UPDATE mesh_settings SET global_serve_upload_kib = NULL WHERE global_serve_upload_kib = {OLD_UPLOAD_KIB}"
    )


def downgrade() -> None:
    op.alter_column("mesh_settings", "global_serve_upload_kib", server_default=sa.text(str(OLD_UPLOAD_KIB)))

    op.execute(
        f"UPDATE mesh_settings SET seed_help_upload_cap_gb = {OLD_SEED_CAP_GB} WHERE seed_help_upload_cap_gb IS NULL"
    )
    _seedCheck("seed_help_upload_cap_gb BETWEEN 1 AND 100000")
    op.alter_column(
        "mesh_settings", "seed_help_upload_cap_gb", nullable=False, server_default=sa.text(str(OLD_SEED_CAP_GB))
    )

    op.execute(
        f"UPDATE mesh_settings SET global_store_cap_mb = {OLD_STORE_MAX_MB} WHERE global_store_cap_mb > {OLD_STORE_MAX_MB}"
    )
    _storeCheck(OLD_STORE_MAX_MB)
