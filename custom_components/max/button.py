"""Cube connection buttons: reconnect and look for the Cube on the network."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_HOST
from .coordinator import MaxConfigEntry, MaxCoordinator
from .entity import MaxEntity
from .maxcube.discovery import async_discover


async def async_setup_entry(
    hass: HomeAssistant, entry: MaxConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities([MaxReconnectButton(coordinator), MaxRediscoverButton(coordinator)])


class _CubeButton(MaxEntity, ButtonEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _key = ""

    def __init__(self, coordinator: MaxCoordinator) -> None:
        super().__init__(coordinator, coordinator.cube)
        self._attr_translation_key = self._key
        self._attr_unique_id = f"{coordinator.cube.serial}_{self._key}"

    @property
    def available(self) -> bool:
        return True  # must work exactly when the Cube is unreachable


class MaxReconnectButton(_CubeButton):
    _key = "reconnect"
    _attr_icon = "mdi:lan-connect"

    async def async_press(self) -> None:
        await self.coordinator.async_reconnect()


class MaxRediscoverButton(_CubeButton):
    """Find the Cube by serial; if it has a new IP, update the entry and reload."""

    _key = "rediscover"
    _attr_icon = "mdi:magnify-scan"

    async def async_press(self) -> None:
        entry = self.coordinator.config_entry
        try:
            cubes = await async_discover()
        except OSError as err:
            raise HomeAssistantError(f"Discovery failed: {err}") from err
        found = next((c for c in cubes if c.serial == self.coordinator.cube.serial), None)
        if found is None:
            raise HomeAssistantError("Cube not found on the network")
        if found.host != entry.data[CONF_HOST]:
            self.hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_HOST: found.host}
            )
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        else:
            await self.coordinator.async_reconnect()
