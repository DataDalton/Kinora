"""The alembic head as the migration files declare it, so tests never restate a revision id."""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

_BACKEND = Path(__file__).resolve().parents[2]


def migrationHeads() -> list:
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "app" / "alembic"))
    return list(ScriptDirectory.from_config(config).get_heads())


def migrationHead() -> str:
    """The single head revision. Fails when the chain has more than one."""
    heads = migrationHeads()
    assert len(heads) == 1, f"alembic has {len(heads)} heads: {heads}"
    return heads[0]
