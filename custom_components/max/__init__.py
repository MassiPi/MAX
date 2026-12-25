"""ELV / eQ-3 MAX! Cube integration."""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.typing import ConfigType

from .const import CONF_HOST, DOMAIN, PLATFORMS
from .coordinator import MaxConfigEntry, MaxCoordinator
from .maxcube.discovery import async_discover
from .maxcube.exceptions import MaxCubeError
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

CARD_VERSION = "3.0.0-3"
CARDS = ("max-schedule-card.js", "max-vacation-card.js")

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    frontend = Path(__file__).parent / "frontend"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(f"/{DOMAIN}_static/{card}", str(frontend / card), True) for card in CARDS]
    )
    for card in CARDS:
        add_extra_js_url(hass, f"/{DOMAIN}_static/{card}?v={CARD_VERSION}")
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MaxConfigEntry) -> bool:
    coordinator = MaxCoordinator(hass, entry)
    try:
        try:
            await coordinator.cube.connect()
        except MaxCubeError:
            # Maybe the Cube got a new IP from DHCP: look for it by serial.
            if not await _async_follow_new_ip(hass, entry):
                raise
            await coordinator.async_close()
            coordinator = MaxCoordinator(hass, entry)
            await coordinator.cube.connect()
    except MaxCubeError as err:
        await coordinator.async_close()
        ir.async_create_issue(
            hass,
            DOMAIN,
            "cube_unavailable",
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="cube_unavailable",
        )
        raise ConfigEntryNotReady(f"MAX! Cube not reachable: {err}") from err

    await coordinator.async_config_entry_first_refresh()
    ir.async_delete_issue(hass, DOMAIN, "cube_unavailable")

    entry.runtime_data = coordinator
    # Legacy access path (kept for anything still reading hass.data)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    _async_remove_room_devices(hass, entry)
    # Register the Cube first: its registry id is needed as via_device_id
    # by every other device (via_device by identifier is deprecated).
    cube = coordinator.cube
    coordinator.cube_device_id = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, cube.serial)},
        serial_number=cube.serial,
        name=cube.name,
        manufacturer="eQ-3",
        model=cube.model,
        sw_version=cube.firmware_version,
    ).id
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MaxConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    try:
        await entry.runtime_data.async_close()
    except Exception:  # never block an unload because of a dead socket
        _LOGGER.exception("Error closing MAX! Cube connection")
    hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return True


async def _async_follow_new_ip(hass: HomeAssistant, entry: MaxConfigEntry) -> bool:
    """Update the entry if the Cube with our serial answers from another IP."""
    if not entry.unique_id:
        return False
    try:
        cubes = await async_discover()
    except OSError as err:
        _LOGGER.debug("Discovery failed: %s", err)
        return False
    for cube in cubes:
        if cube.serial == entry.unique_id and cube.host != entry.data[CONF_HOST]:
            _LOGGER.warning("MAX! Cube %s moved to %s, updating", cube.serial, cube.host)
            hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_HOST: cube.host})
            return True
    return False


async def _async_options_updated(hass: HomeAssistant, entry: MaxConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _async_remove_room_devices(hass: HomeAssistant, entry: MaxConfigEntry) -> None:
    """Versions 2.1-2.2 created one "MAX! Room" device per room: remove them.

    Removing the device also removes its climate entity. The wall / radiator
    thermostats already act on the whole room.
    """
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if device.model == "MAX! Room" or any(
            domain == DOMAIN and "_room_" in ident for domain, ident in device.identifiers
        ):
            registry.async_remove_device(device.id)
