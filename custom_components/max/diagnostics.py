"""Diagnostics download (Settings → Devices → MAX! → Download diagnostics)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .coordinator import MaxConfigEntry

TO_REDACT = {CONF_HOST}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MaxConfigEntry
) -> dict[str, Any]:
    cube = entry.runtime_data.cube
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "cube": {
            "serial": cube.serial,
            "rf_address": cube.rf_address,
            "firmware": cube.firmware_version,
            "duty_cycle": cube.duty,
            "free_memory_slots": cube.memory,
            "pending_commands": cube.pending_commands,
            "connected": cube.connected,
        },
        "rooms": [{"id": r.id, "name": r.name, "rf_address": r.rf_address} for r in cube.rooms],
        "devices": [d.to_dict() for d in cube.devices],
        "last_update_success": entry.runtime_data.last_update_success,
    }
