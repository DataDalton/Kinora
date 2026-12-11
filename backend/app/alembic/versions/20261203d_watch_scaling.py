"""watch scaling

Revision ID: watch_scaling
Revises: cast_devices
Create Date: 2026-12-03

Stores what the Watch home and kids profiles used to work out per row on every request, so
their queries read one column or one index per item instead.

Movies, shows, anime and albums gain added_at, the time of the item's newest file or, without
files, of the item itself. A trigger on media_files keeps it current as files are written,
moved and deleted, and a trigger on the item tables sets it for new rows. An index on
added_at serves the recently added order.

name_keys turns a JSONB list into its lower case names, reading both stored shapes (plain
names and {"name": ...} objects). A GIN index on name_keys(genres) of each table serves genre
rows and genre rules, and one on name_keys(keywords) of movies, shows and anime serves keyword
rules such as those of the seasonal collections, without unpacking every row's list.

Movies, shows and anime gain age_rating, the age the item is rated for in the release region,
matching itemAgeRating of the certifications service. certification_ages holds the rating
table of that service, written by this upgrade, and certification_age reads a rating the same
way certificationRank does. A trigger fills age_rating whenever certifications are written,
and a trigger on app_settings fills it again for every item when the release region changes.
A later change to the service's rating table needs a migration that writes the table again.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.services.certifications import MAX_RATING_AGE, RATING_AGES, RATING_PREFIXES

revision: str = "watch_scaling"
down_revision: Union[str, None] = "cast_devices"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Item tables with their media_files owner type.
ADDED_TABLES = {"movies": "movie", "shows": "show", "anime": "anime", "albums": "album"}
RATED_TABLES = ("movies", "shows", "anime")

NAME_KEYS_FUNCTION = """
CREATE OR REPLACE FUNCTION name_keys(entries jsonb) RETURNS text[]
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT COALESCE(array_agg(DISTINCT lower(name)), '{}'::text[]) FROM (
        SELECT COALESCE(g ->> 'name', g #>> '{}') AS name
        FROM jsonb_array_elements(CASE WHEN jsonb_typeof(entries) = 'array' THEN entries ELSE '[]'::jsonb END) g
    ) names
    WHERE name IS NOT NULL AND name <> ''
$$
"""

REFRESH_ADDED_FUNCTION = f"""
CREATE OR REPLACE FUNCTION refresh_item_added_at(kind text, itemId integer) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    newest timestamp;
BEGIN
    IF kind NOT IN ({", ".join(f"'{kind}'" for kind in ADDED_TABLES.values())}) THEN
        RETURN;
    END IF;
    SELECT max(f.created_at) INTO newest FROM media_files f WHERE f.media_type = kind AND f.media_id = itemId;
{"".join(f'''    IF kind = '{kind}' THEN
        UPDATE {table} SET added_at = COALESCE(newest, created_at)
        WHERE id = itemId AND added_at IS DISTINCT FROM COALESCE(newest, created_at);
    END IF;
''' for table, kind in ADDED_TABLES.items())}END;
$$
"""

MEDIA_FILES_ADDED_FUNCTION = """
CREATE OR REPLACE FUNCTION media_files_added_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        PERFORM refresh_item_added_at(OLD.media_type, OLD.media_id);
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        PERFORM refresh_item_added_at(NEW.media_type, NEW.media_id);
    END IF;
    RETURN NULL;
END;
$$
"""

ITEM_ADDED_FUNCTION = """
CREATE OR REPLACE FUNCTION set_item_added_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.added_at := COALESCE(
        (SELECT max(f.created_at) FROM media_files f WHERE f.media_type = TG_ARGV[0] AND f.media_id = NEW.id),
        NEW.created_at,
        now()
    );
    RETURN NEW;
END;
$$
"""

RELEASE_REGION_FUNCTION = """
CREATE OR REPLACE FUNCTION release_region() RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT COALESCE(
        (SELECT NULLIF(upper(btrim(value)), '') FROM app_settings WHERE key = 'release_region'),
        'US'
    )
$$
"""

ITEM_AGE_FUNCTION = """
CREATE OR REPLACE FUNCTION item_age_rating(certs jsonb, region text) RETURNS smallint
LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN floorAge IS NULL THEN baseAge
        WHEN baseAge IS NULL THEN floorAge
        ELSE GREATEST(baseAge, floorAge)
    END::smallint
    FROM (
        SELECT
            min(age) FILTER (WHERE code = '*') AS floorAge,
            COALESCE(
                min(age) FILTER (WHERE code = upper(btrim(region))),
                min(age) FILTER (WHERE code = 'US'),
                min(age) FILTER (WHERE code <> '*')
            ) AS baseAge
        FROM (
            SELECT upper(btrim(j.key)) AS code, certification_age(j.key, j.value) AS age
            FROM jsonb_each_text(CASE WHEN jsonb_typeof(certs) = 'object' THEN certs ELSE '{}'::jsonb END) j
        ) ranked
        WHERE age IS NOT NULL
    ) ages
$$
"""

SET_AGE_FUNCTION = """
CREATE OR REPLACE FUNCTION set_item_age_rating() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.age_rating := item_age_rating(NEW.certifications, release_region());
    RETURN NEW;
END;
$$
"""

REFRESH_AGES_FUNCTION = f"""
CREATE OR REPLACE FUNCTION refresh_age_ratings() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    region text := release_region();
BEGIN
{"".join(f'''    UPDATE {table} SET age_rating = item_age_rating(certifications, region)
    WHERE age_rating IS DISTINCT FROM item_age_rating(certifications, region);
''' for table in RATED_TABLES)}    RETURN NULL;
END;
$$
"""


def certificationAgeFunction() -> str:
    """certification_age, the SQL form of certificationRank, with the prefixes of RATING_PREFIXES."""
    prefixChecks = []
    for country, prefixes in RATING_PREFIXES.items():
        for prefix in prefixes:
            dashed = (
                f"""
            IF found IS NULL AND '{prefix}' = 'K' THEN
                SELECT a.age INTO found FROM certification_ages a
                WHERE a.country = countryCode AND a.rating = 'K-' || stripped;
            END IF;"""
                if prefix == "K"
                else ""
            )
            prefixChecks.append(f"""
        IF countryCode = '{country}' AND left(ratingValue, {len(prefix)}) = '{prefix}' THEN
            stripped := ltrim(substr(ratingValue, {len(prefix) + 1}), '-');
            SELECT a.age INTO found FROM certification_ages a
            WHERE a.country = countryCode AND a.rating = stripped;{dashed}
            IF found IS NOT NULL THEN
                RETURN found;
            END IF;
        END IF;""")
    return f"""
CREATE OR REPLACE FUNCTION certification_age(code text, rating text) RETURNS smallint
LANGUAGE plpgsql STABLE AS $$
DECLARE
    countryCode text := upper(btrim(COALESCE(code, '')));
    ratingValue text := upper(regexp_replace(COALESCE(rating, ''), '\\s+', '', 'g'));
    found smallint;
    stripped text;
    ageMatch text[];
BEGIN
    IF ratingValue = '' THEN
        RETURN NULL;
    END IF;
    SELECT a.age INTO found FROM certification_ages a WHERE a.country = countryCode AND a.rating = ratingValue;
    IF found IS NOT NULL THEN
        RETURN found;
    END IF;{"".join(prefixChecks)}
    ageMatch := regexp_match(ratingValue, '^([0-9]{{1,2}})\\+?$');
    IF ageMatch IS NOT NULL AND ageMatch[1]::int <= {MAX_RATING_AGE} THEN
        RETURN ageMatch[1]::smallint;
    END IF;
    RETURN NULL;
END;
$$
"""


def writeRatingTable() -> None:
    """Replace certification_ages with the rating table of the certifications service."""
    op.execute("DELETE FROM certification_ages")
    rows = [
        {"country": country, "rating": rating, "age": age}
        for country, ratings in RATING_AGES.items()
        for rating, age in ratings.items()
    ]
    table = sa.table(
        "certification_ages",
        sa.column("country", sa.String),
        sa.column("rating", sa.String),
        sa.column("age", sa.SmallInteger),
    )
    op.bulk_insert(table, rows)


def upgrade() -> None:
    # Added time.
    for table, kind in ADDED_TABLES.items():
        op.add_column(table, sa.Column("added_at", sa.DateTime(), nullable=True))
        op.execute(f"""
            UPDATE {table} x SET added_at = COALESCE(
                (SELECT max(f.created_at) FROM media_files f WHERE f.media_type = '{kind}' AND f.media_id = x.id),
                x.created_at
            )
            """)
        op.alter_column(table, "added_at", nullable=False, server_default=sa.text("now()"))
        op.execute(f"CREATE INDEX idx_{table}_added_at ON {table} (added_at DESC NULLS LAST, id DESC)")
    op.execute(REFRESH_ADDED_FUNCTION)
    op.execute(MEDIA_FILES_ADDED_FUNCTION)
    op.execute(ITEM_ADDED_FUNCTION)
    op.execute("""
        CREATE TRIGGER media_files_added_at
        AFTER INSERT OR DELETE OR UPDATE OF media_type, media_id, created_at ON media_files
        FOR EACH ROW EXECUTE FUNCTION media_files_added_at()
        """)
    for table, kind in ADDED_TABLES.items():
        op.execute(f"""
            CREATE TRIGGER {table}_added_at BEFORE INSERT OR UPDATE OF created_at ON {table}
            FOR EACH ROW EXECUTE FUNCTION set_item_added_at('{kind}')
            """)

    # Genre and keyword names.
    op.execute(NAME_KEYS_FUNCTION)
    for table in ADDED_TABLES:
        op.execute(f"CREATE INDEX idx_{table}_genre_keys ON {table} USING gin (name_keys(genres))")
    for table in RATED_TABLES:
        op.execute(f"CREATE INDEX idx_{table}_keyword_keys ON {table} USING gin (name_keys(keywords))")

    # Age ratings.
    op.create_table(
        "certification_ages",
        sa.Column("country", sa.String(length=8), nullable=False),
        sa.Column("rating", sa.String(length=32), nullable=False),
        sa.Column("age", sa.SmallInteger(), nullable=False),
        sa.PrimaryKeyConstraint("country", "rating"),
    )
    writeRatingTable()
    op.execute(certificationAgeFunction())
    op.execute(RELEASE_REGION_FUNCTION)
    op.execute(ITEM_AGE_FUNCTION)
    op.execute(SET_AGE_FUNCTION)
    op.execute(REFRESH_AGES_FUNCTION)
    for table in RATED_TABLES:
        op.add_column(table, sa.Column("age_rating", sa.SmallInteger(), nullable=True))
        op.execute(f"UPDATE {table} SET age_rating = item_age_rating(certifications, release_region())")
        op.execute(f"""
            CREATE TRIGGER {table}_age_rating BEFORE INSERT OR UPDATE OF certifications ON {table}
            FOR EACH ROW EXECUTE FUNCTION set_item_age_rating()
            """)
    op.execute("""
        CREATE TRIGGER app_settings_release_region AFTER INSERT OR UPDATE ON app_settings
        FOR EACH ROW WHEN (NEW.key = 'release_region') EXECUTE FUNCTION refresh_age_ratings()
        """)
    op.execute("""
        CREATE TRIGGER app_settings_release_region_removed AFTER DELETE ON app_settings
        FOR EACH ROW WHEN (OLD.key = 'release_region') EXECUTE FUNCTION refresh_age_ratings()
        """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS app_settings_release_region_removed ON app_settings")
    op.execute("DROP TRIGGER IF EXISTS app_settings_release_region ON app_settings")
    for table in RATED_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS {table}_age_rating ON {table}")
        op.drop_column(table, "age_rating")
    for function in (
        "refresh_age_ratings()",
        "set_item_age_rating()",
        "item_age_rating(jsonb, text)",
        "release_region()",
        "certification_age(text, text)",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    op.drop_table("certification_ages")

    for table in RATED_TABLES:
        op.execute(f"DROP INDEX IF EXISTS idx_{table}_keyword_keys")
    for table in ADDED_TABLES:
        op.execute(f"DROP INDEX IF EXISTS idx_{table}_genre_keys")
    op.execute("DROP FUNCTION IF EXISTS name_keys(jsonb)")

    op.execute("DROP TRIGGER IF EXISTS media_files_added_at ON media_files")
    for table in ADDED_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS {table}_added_at ON {table}")
        op.execute(f"DROP INDEX IF EXISTS idx_{table}_added_at")
        op.drop_column(table, "added_at")
    for function in ("set_item_added_at()", "media_files_added_at()", "refresh_item_added_at(text, integer)"):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
