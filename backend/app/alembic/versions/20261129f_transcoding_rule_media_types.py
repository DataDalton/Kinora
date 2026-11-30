"""transcoding rule media types default without quote characters

Revision ID: transcoding_rule_media_types
Revises: notification_url_and_defaults
Create Date: 2026-11-29

The column default was written as {'movie','show','anime'}, so a rule created without media
types stored the quote marks as part of each value and never matched a file. The default
becomes {movie,show,anime} and quoted values in existing rows lose their quote marks.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "transcoding_rule_media_types"
down_revision: Union[str, None] = "notification_url_and_defaults"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE transcoding_rules ALTER COLUMN media_types SET DEFAULT '{movie,show,anime}'")
    op.execute(
        "UPDATE transcoding_rules SET media_types = ARRAY(SELECT btrim(value, '''') FROM unnest(media_types) AS value) "
        "WHERE EXISTS (SELECT 1 FROM unnest(media_types) AS value WHERE value LIKE '''%''')"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE transcoding_rules ALTER COLUMN media_types SET DEFAULT '{''movie'',''show'',''anime''}'")
