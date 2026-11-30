"""Mesh labels, bounds and enums, the malware confirmation, indexer form values and discover genres each have one home."""

import asyncio
import pathlib
import re

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1.endpoints import discover, indexers, mesh
from app.services import media_types
from app.services.indexers import search_context
from app.services.indexers.custom import common, definition
from app.services.mesh import globalrecords, globalserve, preview, protocol, publish, records, reports

MIGRATIONS = pathlib.Path(__file__).resolve().parents[2] / "app" / "alembic" / "versions"


def _between(text: str, column: str):
    match = re.search(rf"{column} BETWEEN ([0-9.]+) AND ([0-9.]+)", text)
    assert match, column
    return tuple(float(part) for part in match.groups())


def test_every_kind_and_choice_has_one_label():
    names = (
        list(reports.SWITCHES)
        + list(reports.MODES)
        + list(reports.SERVE_SWITCHES)
        + list(reports.USE_CHOICES)
        + list(reports.BACKUP_SWITCHES)
        + list(globalrecords.GLOBAL_SWITCHES)
    )
    for name in names:
        assert name in reports.KIND_LABELS, name
    for module in (globalrecords, preview, publish):
        assert not hasattr(module, "KIND_LABELS"), module.__name__


def test_shared_global_kinds_use_the_one_label():
    for entry in globalrecords.sharedKinds({}):
        assert entry["label"] == reports.KIND_LABELS[entry["kind"]]


def test_switch_catalog_covers_every_feature_column():
    catalog = reports.switchCatalog()
    columns = {column for entry in catalog for column in (entry["share"], entry["use"]) if column}
    assert columns == set(reports.FEATURE_COLUMNS)
    assert {entry["kind"] for entry in catalog if entry["share"] is None} == set(reports.USE_CHOICES)


def test_use_only_kinds_are_use_choices_and_mesh_peers():
    assert reports.USE_ONLY_KINDS == set(reports.USE_CHOICES) | {"peers"}


def test_features_update_follows_the_feature_columns():
    assert list(mesh.MeshFeaturesUpdate.model_fields) == list(reports.FEATURE_COLUMNS)
    assert mesh.MeshFeaturesUpdate().model_dump() == {column: None for column in reports.FEATURE_COLUMNS}


def test_site_states_have_one_tuple():
    assert protocol.GLOBAL_STATUS_STATES is records.INDEXER_STATES


def _serve(**changes):
    body = {
        "serve_mode": "invite",
        "raise_upload_slots": False,
        "seed_help_mode": "off",
        "seed_help_scope": "library",
        "seed_help_rare": False,
        "seed_help_max_torrents": 5,
        "seed_help_upload_cap_gb": None,
        "seed_help_stop_hours": None,
        "seed_help_stop_ratio": None,
        "seed_help_stop_action": "pause",
    }
    body.update(changes)
    return mesh.ServeUpdate(**body)


@pytest.mark.parametrize("column", sorted(reports.SEED_HELP_BOUNDS))
def test_seed_help_bounds_match_the_database_and_the_request(column):
    text = (MIGRATIONS / "20261126j_mesh_serve.py").read_text(encoding="utf-8")
    low, high = reports.SEED_HELP_BOUNDS[column]
    assert _between(text, column) == (float(low), float(high))
    _serve(**{column: low})
    _serve(**{column: high})
    with pytest.raises(ValidationError):
        _serve(**{column: high * 2})


def test_seed_help_and_mode_values_come_from_their_tuples():
    for scope in reports.SEED_HELP_SCOPES:
        _serve(seed_help_scope=scope)
    for action in reports.SEED_HELP_STOP_ACTIONS:
        _serve(seed_help_stop_action=action)
    for mode in reports.GLOBAL_MODE_VALUES:
        _serve(serve_mode=mode)
        mesh.PeerModesUpdate(have_mode="off", peers_mode=mode)
    with pytest.raises(ValidationError):
        _serve(seed_help_scope="elsewhere")
    with pytest.raises(ValidationError):
        _serve(seed_help_stop_action="delete")
    with pytest.raises(ValidationError):
        _serve(seed_help_mode="invite_global")
    text = (MIGRATIONS / "20261126j_mesh_serve.py").read_text(encoding="utf-8")
    assert "seed_help_stop_action IN ('pause', 'remove')" in text
    assert reports.SEED_HELP_STOP_ACTIONS == ("pause", "remove")
    assert set(reports.SEED_HELP_SCOPE_LABELS) == set(reports.SEED_HELP_SCOPES)
    assert set(reports.SEED_HELP_STOP_ACTION_LABELS) == set(reports.SEED_HELP_STOP_ACTIONS)


def test_backup_hold_cap_bounds_match_the_database_and_the_request():
    text = (MIGRATIONS / "20261126k_mesh_backup.py").read_text(encoding="utf-8")
    low, high = reports.BACKUP_HOLD_CAP_KB_MIN, reports.BACKUP_HOLD_CAP_KB_MAX
    assert _between(text, "backup_hold_cap_kb") == (float(low), float(high))
    base = {"backup_store": True, "backup_hold": True, "backup_include_key": False}
    mesh.BackupSettingsUpdate(**base, backup_hold_cap_kb=low)
    mesh.BackupSettingsUpdate(**base, backup_hold_cap_kb=high)
    with pytest.raises(ValidationError):
        mesh.BackupSettingsUpdate(**base, backup_hold_cap_kb=low - 1)


@pytest.mark.parametrize("column", sorted(globalserve.CAP_BOUNDS))
def test_global_serve_caps_request_uses_the_cap_bounds(column):
    low, high = globalserve.CAP_BOUNDS[column]
    mesh.GlobalServeCapsUpdate(**{column: low})
    mesh.GlobalServeCapsUpdate(**{column: high})
    with pytest.raises(ValidationError):
        mesh.GlobalServeCapsUpdate(**{column: high + 1})
    with pytest.raises(ValidationError):
        mesh.GlobalServeCapsUpdate(**{column: low - 1})


def test_malware_confirmation_refuses_with_a_code(monkeypatch):
    async def reported(conn, infoHash):
        return True

    monkeypatch.setattr(reports, "isMalwareReported", reported)
    with pytest.raises(HTTPException) as caught:
        asyncio.run(reports.requireMalwareConfirmation(None, "a" * 40, False, "admin", "Release x"))
    assert caught.value.status_code == 409
    assert caught.value.detail["code"] == reports.MALWARE_CONFIRM_CODE
    asyncio.run(reports.requireMalwareConfirmation(None, "a" * 40, True, "admin", "Release x"))


def test_malware_confirmation_passes_unreported_torrents(monkeypatch):
    async def reported(conn, infoHash):
        return False

    monkeypatch.setattr(reports, "isMalwareReported", reported)
    asyncio.run(reports.requireMalwareConfirmation(None, "a" * 40, False, "admin", "Release x"))


def test_indexer_scopes_and_tiers_have_one_home():
    assert definition.SCOPES is media_types.SCOPES
    assert not hasattr(search_context, "SCOPES")
    assert not hasattr(common, "SCOPE_NAMES")
    assert common.TRUST_TIERS == tuple(common.TRUST_TIER_INFO)
    options = asyncio.run(indexers.indexer_options(current_user=None))
    assert [scope["id"] for scope in options["scopes"]] == list(media_types.SCOPES)
    assert [tier["id"] for tier in options["trust_tiers"]] == list(common.TRUST_TIERS)
    assert options["defaults"]["trust_tier"] == common.DEFAULT_TRUST_TIER
    assert options["defaults"]["min_interval_seconds"] == common.DEFAULT_MIN_INTERVAL_SECONDS


def test_an_empty_indexer_interval_means_the_default():
    body = indexers.IndexerWrite(name="x", kind="torznab")
    assert body.min_interval_seconds is None
    assert common.IndexerConfig(id=1, name="x", kind="torznab", baseUrl="").minIntervalSeconds == (
        common.DEFAULT_MIN_INTERVAL_SECONDS
    )
    with pytest.raises(ValidationError):
        indexers.IndexerWrite(name="x", kind="torznab", min_interval_seconds=common.MAX_MIN_INTERVAL_SECONDS + 1)


def test_discover_serves_its_genres():
    served = asyncio.run(discover.list_genres(current_user=None))
    assert [genre["key"] for genre in served] == list(discover.GENRES)
    for genre in served:
        assert genre["label"] and genre["name"]
