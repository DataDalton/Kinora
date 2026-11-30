"""permission definitions read from the code

Revision ID: permissions_from_code
Revises: season_folders
Create Date: 2026-11-29

The permissions table was seeded once and never received system.downloads, so no group
outside the administrator could hold it. The API now lists and validates permissions from
app.core.permissions, and the table is dropped. The Media Manager group, which every
self-registered account joins, gets the system.downloads permission its definition lists.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "permissions_from_code"
down_revision: Union[str, None] = "season_folders"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (name, display name, description, category) of every permission at this revision, frozen
# so the downgrade rebuilds the table without reading the code.
PERMISSION_ROWS = (
    ("system.admin", "System Administrator", "Full system access with all permissions", "system"),
    ("system.settings", "Manage Settings", "View and modify system settings", "system"),
    ("system.users", "Manage Users", "Create, edit, and delete users", "system"),
    ("system.groups", "Manage Groups", "Create, edit, and delete permission groups", "system"),
    ("system.logs", "View Logs", "View system logs and activity", "system"),
    ("system.downloads", "Manage Downloads", "Monitor and control the download client, seeding, and VPN", "system"),
    ("movies.view", "View Movies", "View movie library and details", "movies"),
    ("movies.manage", "Manage Movies", "Add, edit, and delete movies", "movies"),
    ("movies.request", "Request Movies", "Submit movie requests for approval", "movies"),
    ("movies.approve", "Approve Movie Requests", "Approve or deny movie requests", "movies"),
    ("movies.download", "Download Movies", "Trigger movie downloads and searches", "movies"),
    ("shows.view", "View Shows", "View TV show library and details", "shows"),
    ("shows.manage", "Manage Shows", "Add, edit, and delete TV shows", "shows"),
    ("shows.request", "Request Shows", "Submit TV show requests for approval", "shows"),
    ("shows.approve", "Approve Show Requests", "Approve or deny TV show requests", "shows"),
    ("shows.download", "Download Shows", "Trigger TV show downloads and searches", "shows"),
    ("anime.view", "View Anime", "View anime library and details", "anime"),
    ("anime.manage", "Manage Anime", "Add, edit, and delete anime", "anime"),
    ("anime.request", "Request Anime", "Submit anime requests for approval", "anime"),
    ("anime.approve", "Approve Anime Requests", "Approve or deny anime requests", "anime"),
    ("anime.download", "Download Anime", "Trigger anime downloads and searches", "anime"),
    ("music.view", "View Music", "View music library and details", "music"),
    ("music.manage", "Manage Music", "Add, edit, and delete music", "music"),
    ("music.request", "Request Music", "Submit music requests for approval", "music"),
    ("music.approve", "Approve Music Requests", "Approve or deny music requests", "music"),
    ("music.download", "Download Music", "Trigger music downloads and searches", "music"),
    ("requests.view", "View Requests", "View all pending requests", "system"),
    ("requests.manage", "Manage Requests", "Approve, deny, or modify any request", "system"),
    ("users.password.self", "Change Own Password", "Change your own account password", "users"),
    ("users.password.reset", "Reset User Passwords", "Reset passwords for other users", "users"),
)


def upgrade() -> None:
    op.drop_index("idx_permissions_category", table_name="permissions")
    op.drop_index("idx_permissions_name", table_name="permissions")
    op.drop_table("permissions")
    op.execute("""
        INSERT INTO permission_group_permissions (group_id, permission_name)
        SELECT id, 'system.downloads' FROM permission_groups WHERE name = 'media_manager'
        ON CONFLICT DO NOTHING
        """)


def downgrade() -> None:
    # The Media Manager grant stays, since an administrator may rely on it by now.
    permissions = op.create_table(
        "permissions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), unique=True, nullable=False),
        sa.Column("display_name", sa.String(100), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("category", sa.String(50), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()")),
    )
    op.create_index("idx_permissions_name", "permissions", ["name"])
    op.create_index("idx_permissions_category", "permissions", ["category"])
    op.bulk_insert(
        permissions,
        [
            {"name": name, "display_name": displayName, "description": description, "category": category}
            for name, displayName, description, category in PERMISSION_ROWS
        ],
    )
