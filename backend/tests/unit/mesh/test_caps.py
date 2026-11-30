"""Mesh upload and connection caps with null as no limit, and the bounds the settings API models accept."""

import pytest
from pydantic import ValidationError

import app.api.v1.endpoints.mesh as meshApi
from app.services.mesh import globalrecords, globalserve, reports, seedhelp

GIB = 1024**3
CUSTOM = {"global_serve_limits": "custom"}
SERVE_BASE = dict(
    serve_mode="invite",
    raise_upload_slots=False,
    seed_help_mode="off",
    seed_help_scope="library",
    seed_help_rare=False,
    seed_help_max_torrents=5,
    seed_help_stop_action="pause",
)


def accepts(model, **values):
    try:
        model(**values)
        return True
    except ValidationError:
        return False


# Seed help upload cap


@pytest.mark.parametrize(
    "row, expected",
    [({"seed_help_upload_cap_gb": None}, None), ({}, None), ({"seed_help_upload_cap_gb": 50}, 50 * GIB)],
    ids=["null", "missing", "50 GB"],
)
def test_seed_help_cap_in_bytes(row, expected):
    assert seedhelp._capBytes(row) == expected


@pytest.mark.parametrize(
    "uploaded, cap, over",
    [(10**18, None, False), (0, None, False), (2 * GIB, 2 * GIB, True), (GIB, 2 * GIB, False)],
    ids=["no cap", "zero against no cap", "at the cap", "under the cap"],
)
def test_seed_help_over_upload_cap(uploaded, cap, over):
    assert seedhelp.overUploadCap(uploaded, cap) is over


# Stranger caps


def test_blank_custom_caps_hold_no_upload_limit_and_stop_at_the_ceilings():
    blank = globalserve.capsFor(
        {**CUSTOM, "global_serve_max_peers": None, "global_serve_max_torrents": None, "global_serve_upload_kib": None}
    )
    assert blank["upload_kib"] is None
    assert blank["max_peers"] == globalserve.PEER_CEILING == 16
    assert blank["max_torrents"] == globalserve.TORRENT_CEILING == 20


@pytest.mark.parametrize(
    "peers, torrents, uploadKib, expected",
    [
        (16, 20, 1024, (16, 20, 1024)),
        (99, 99, 16, (16, 20, 16)),
        (3, 2, 16, (3, 2, 16)),
    ],
    ids=["at the ceiling", "above the ceiling", "under the ceiling"],
)
def test_custom_caps_are_held_to_the_ceilings(peers, torrents, uploadKib, expected):
    result = globalserve.capsFor(
        {
            **CUSTOM,
            "global_serve_max_peers": peers,
            "global_serve_max_torrents": torrents,
            "global_serve_upload_kib": uploadKib,
        }
    )
    assert (result["max_peers"], result["max_torrents"], result["upload_kib"]) == expected


def test_automatic_limits_ignore_the_null_custom_upload_rate():
    auto = globalserve.capsFor({"global_serve_limits": "auto", "global_serve_upload_kib": None})
    assert auto["upload_kib"] == globalserve.STALE_CAPS["upload_kib"]


def test_ceilings_sent_to_the_page():
    ceilings = globalserve.ceilings()
    assert ceilings["max_peers"] == 16 and ceilings["max_torrents"] == 20


# API models


def test_global_space_bounds():
    model = meshApi.GlobalMeshUpdate
    assert (globalrecords.STORE_CAP_MB_MIN, globalrecords.STORE_CAP_MB_MAX) == (16, 10240)
    assert accepts(model, enabled=False, store_cap_mb=10240)
    assert accepts(model, enabled=False, store_cap_mb=16)
    assert not accepts(model, enabled=False, store_cap_mb=10241)
    assert not accepts(model, enabled=False, store_cap_mb=15)


def test_seed_help_cap_model_bounds():
    model = meshApi.ServeUpdate
    assert accepts(model, **SERVE_BASE, seed_help_upload_cap_gb=None)
    assert model(**SERVE_BASE).seed_help_upload_cap_gb is None
    assert accepts(model, **SERVE_BASE, seed_help_upload_cap_gb=1)
    assert accepts(model, **SERVE_BASE, seed_help_upload_cap_gb=100000)
    assert not accepts(model, **SERVE_BASE, seed_help_upload_cap_gb=0)


def test_stranger_caps_model_bounds():
    model = meshApi.GlobalServeCapsUpdate
    blank = model(mode="custom")
    assert blank.global_serve_max_peers is None and blank.global_serve_upload_kib is None
    assert accepts(
        model, mode="custom", global_serve_max_peers=16, global_serve_max_torrents=20, global_serve_upload_kib=102400
    )
    assert not accepts(model, mode="custom", global_serve_max_peers=17)
    assert not accepts(model, global_serve_max_torrents=21)
    assert not accepts(model, mode="sometimes")


def test_backup_settings_model_has_no_copies_choice():
    assert "backup_copies" not in reports.BACKUP_COLUMNS
    assert "backup_copies" not in meshApi.BackupSettingsUpdate.model_fields
    body = meshApi.BackupSettingsUpdate(
        backup_store=True, backup_hold=False, backup_hold_cap_kb=1024, backup_include_key=False, backup_copies=7
    )
    assert "backup_copies" not in body.model_dump(), "an old body sending copies is accepted with the field dropped"


def test_backup_space_column_default_is_accepted():
    assert accepts(
        meshApi.BackupSettingsUpdate,
        backup_store=False,
        backup_hold=False,
        backup_hold_cap_kb=2048,
        backup_include_key=False,
    )
