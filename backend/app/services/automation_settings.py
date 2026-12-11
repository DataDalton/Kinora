"""
Download automation settings stored on the enabled qBittorrent client.

The automation_settings column holds only what an administrator saved. Every reader goes
through loadAutomation, which lays the stored values over the AutomationSettings defaults,
so a key that was never saved reads as the same default the settings page shows.
"""

import json
import logging
from typing import Any, Dict, List, Literal, Optional

import annotated_types
import asyncpg
from pydantic import BaseModel, Field, ValidationError, ValidationInfo, field_validator

from app.core.config import settings

logger = logging.getLogger(__name__)

BYTES_PER_GB = 1024**3

# Accepted minimum free space per unit, with the slider step and the value the settings
# page switches to when the unit changes.
DISK_FREE_UNITS: Dict[str, Dict[str, int]] = {
    "gb": {"min": 5, "max": 500, "step": 5, "default": 10},
    "percent": {"min": 1, "max": 50, "step": 1, "default": 10},
}


class AutomationSettings(BaseModel):
    active_peer_pause_enabled: bool = False
    active_peer_pause_minutes: int = Field(30, ge=1)
    # On by default. It holds only torrents with few seeders, where one more seed matters most.
    rare_seed_preserve_enabled: bool = True
    rare_seed_threshold: int = Field(5, ge=1, le=30)
    offpeak_enabled: bool = False
    # The off-peak window is the period during which the throttle or pause action applies.
    offpeak_start_hour: int = Field(0, ge=0, le=24)
    offpeak_end_hour: int = Field(8, ge=0, le=24)
    offpeak_action: Literal["alt_speed", "pause"] = "alt_speed"
    # Days the window applies on, 0 for Monday through 6 for Sunday. Empty means every day.
    offpeak_days: List[int] = []
    # On by default so new downloads pause before the disk fills. A percentage
    # suits every disk size without the administrator choosing a number first.
    disk_pause_enabled: bool = True
    # Declared before disk_min_free_gb so the value's validator can read the unit.
    disk_min_free_unit: Literal["gb", "percent"] = "percent"
    disk_min_free_gb: int = Field(DISK_FREE_UNITS["percent"]["default"], ge=1)
    auto_recovery_enabled: bool = False
    stall_timeout_minutes: int = Field(60, ge=1)
    seed_then_cleanup_enabled: bool = False
    # gluetun ships in the default docker-compose, so integration is on by default
    # and points at the bundled control server. Users on a custom setup can turn it off.
    gluetun_enabled: bool = True
    gluetun_url: str = settings.GLUETUN_URL
    vpn_kill_switch_enabled: bool = True
    vpn_port_sync_enabled: bool = True
    # qBittorrent's forwarded port for providers that assign static ports in their own
    # dashboard (AirVPN). Kinora opens it in gluetun's firewall. Providers that gluetun
    # forwards for itself (PIA, ProtonVPN) leave this empty.
    vpn_forwarded_port: Optional[int] = Field(None, ge=1, le=65535)
    # The Kinora mesh's own forwarded port, opened alongside qBittorrent's the same way.
    mesh_forwarded_port: Optional[int] = Field(None, ge=1, le=65535)
    # Global and alternative speed limits in KiB/s. 0 means unlimited.
    dl_limit_kbps: int = Field(0, ge=0)
    up_limit_kbps: int = Field(0, ge=0)
    alt_dl_limit_kbps: int = Field(0, ge=0)
    alt_up_limit_kbps: int = Field(0, ge=0)

    @field_validator("offpeak_days")
    @classmethod
    def _checkDays(cls, days: List[int]) -> List[int]:
        if any(day < 0 or day > 6 for day in days):
            raise ValueError("Days run from 0 for Monday to 6 for Sunday")
        return sorted(set(days))

    @field_validator("disk_min_free_gb")
    @classmethod
    def _checkDiskFree(cls, value: int, info: ValidationInfo) -> int:
        unit = DISK_FREE_UNITS.get(info.data.get("disk_min_free_unit", "gb"))
        if unit and not unit["min"] <= value <= unit["max"]:
            raise ValueError(f"Minimum free space must be between {unit['min']} and {unit['max']}")
        return value


def _fieldBounds(model: type[BaseModel]) -> Dict[str, Dict[str, float]]:
    """The ge and le bounds declared on each numeric field of a model, keyed by field name."""
    bounds: Dict[str, Dict[str, float]] = {}
    for name, field in model.model_fields.items():
        entry: Dict[str, float] = {}
        for rule in field.metadata:
            if isinstance(rule, annotated_types.Ge):
                entry["min"] = rule.ge
            elif isinstance(rule, annotated_types.Le):
                entry["max"] = rule.le
        if entry:
            bounds[name] = entry
    return bounds


def automationLimits() -> Dict[str, Any]:
    """The accepted ranges of the automation settings, served to the settings page for its sliders."""
    return {"fields": _fieldBounds(AutomationSettings), "disk_min_free_by_unit": DISK_FREE_UNITS}


def parseAutomation(raw: Any) -> Dict[str, Any]:
    """
    The stored automation dict. Rows written before the pool's jsonb codec was relied on
    hold the dict encoded as a JSON string, which is decoded here.
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return dict(raw) if isinstance(raw, dict) else {}


def mergeAutomation(raw: Any) -> Dict[str, Any]:
    """
    Stored automation values laid over the model defaults. A stored value the model rejects
    is replaced by its default, and keys outside the model, such as the encrypted gluetun
    API key, are kept.
    """
    stored = parseAutomation(raw)
    known = {key: value for key, value in stored.items() if key in AutomationSettings.model_fields}
    while True:
        try:
            model = AutomationSettings.model_validate(known)
            break
        except ValidationError as error:
            rejected = {str(issue["loc"][0]) for issue in error.errors() if issue["loc"]}
            if not rejected & known.keys():
                model = AutomationSettings()
                break
            for key in rejected & known.keys():
                logger.warning(f"Ignoring the stored automation value {key}={known.pop(key)!r}, using the default")
    extras = {key: value for key, value in stored.items() if key not in AutomationSettings.model_fields}
    return {**model.model_dump(), **extras}


async def enabledClientRow(conn: asyncpg.Connection) -> Optional[asyncpg.Record]:
    """The enabled qBittorrent download client row, which holds the automation settings."""
    return await conn.fetchrow("""
        SELECT * FROM download_clients
        WHERE client_type = 'qbittorrent' AND is_enabled = TRUE
        ORDER BY id
        LIMIT 1
        """)


async def loadAutomation(conn: asyncpg.Connection) -> Dict[str, Any]:
    """The automation settings of the enabled client, or the defaults when there is none."""
    row = await enabledClientRow(conn)
    return mergeAutomation(row["automation_settings"] if row else None)
