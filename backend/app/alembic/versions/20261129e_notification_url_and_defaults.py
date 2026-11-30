"""notification click targets, transcoding defaults and 2FA backup code arrays

Revision ID: notification_url_and_defaults
Revises: permissions_from_code
Create Date: 2026-11-29

Every notification stores the page a click opens, worked out once when it is created, so
Web Push, toasts and the notification list all open the same page. Existing rows get the
page their media item or type pointed at. transcoding_profiles.is_system defaults to false
and transcoding_jobs.progress to zero, so a row inserted without them reads correctly.
user_totp.backup_codes rows written as a JSON string holding the list become the list.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "notification_url_and_defaults"
down_revision: Union[str, None] = "permissions_from_code"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Click targets at this revision, frozen so the migration never reads the code.
MEDIA_PATHS = (
    ("movie", "/movies/"),
    ("show", "/shows/"),
    ("anime", "/anime/"),
    ("album", "/music/album/"),
)
DOWNLOADS_PAGE_TYPES = ("vpn_killswitch", "vpn_restored", "port_drift", "auto_recovery", "validation_failed")


def upgrade() -> None:
    op.execute("ALTER TABLE notifications ADD COLUMN url VARCHAR(500)")
    for mediaType, prefix in MEDIA_PATHS:
        op.execute(f"""
            UPDATE notifications SET url = '{prefix}' || (data->>'media_id')
            WHERE data->>'media_type' = '{mediaType}' AND data->>'media_id' IS NOT NULL
            """)
    downloadTypes = ", ".join(f"'{t}'" for t in DOWNLOADS_PAGE_TYPES)
    op.execute(f"UPDATE notifications SET url = '/downloads' WHERE url IS NULL AND type IN ({downloadTypes})")
    op.execute("UPDATE notifications SET url = '/notifications' WHERE url IS NULL")
    op.execute("ALTER TABLE notifications ALTER COLUMN url SET NOT NULL")

    op.execute("UPDATE transcoding_profiles SET is_system = FALSE WHERE is_system IS NULL")
    op.execute("ALTER TABLE transcoding_profiles ALTER COLUMN is_system SET DEFAULT FALSE")
    op.execute("UPDATE transcoding_jobs SET progress = 0 WHERE progress IS NULL")
    op.execute("ALTER TABLE transcoding_jobs ALTER COLUMN progress SET DEFAULT 0")

    op.execute("""
        UPDATE user_totp SET backup_codes = (backup_codes #>> '{}')::jsonb
        WHERE jsonb_typeof(backup_codes) = 'string'
        """)


def downgrade() -> None:
    # The code before this revision reads backup codes as a JSON string holding the list.
    op.execute("""
        UPDATE user_totp SET backup_codes = to_jsonb(backup_codes::text)
        WHERE jsonb_typeof(backup_codes) = 'array'
        """)
    op.execute("ALTER TABLE transcoding_jobs ALTER COLUMN progress DROP DEFAULT")
    op.execute("ALTER TABLE transcoding_profiles ALTER COLUMN is_system DROP DEFAULT")
    op.execute("ALTER TABLE notifications DROP COLUMN url")
