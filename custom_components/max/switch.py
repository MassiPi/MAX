"""Switches: wall thermostat display (measured / target temperature)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .coordinator import MaxConfigEntry, MaxCoordinator
from .entity import MaxEntity
from .maxcube.device import MaxDevice


async def async_setup_entry(
    hass: HomeAssistant, entry: MaxConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    walls = [d for d in coordinator.cube.devices if d.is_wallthermostat()]
    entities: list[MaxDisplaySwitch] = [MaxDisplaySwitch(coordinator, d) for d in walls]
    async_add_entities(entities)


class MaxDisplaySwitch(MaxEntity, RestoreEntity, SwitchEntity):
    """On = the display shows the measured temperature, off = the target.

    The Cube does not report this setting: the state is the last value written
    (restored across restarts). It is "unknown" until you set it once.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "display_actual"
    _attr_icon = "mdi:thermometer-check"
    _attr_assumed_state = True

    def __init__(self, coordinator: MaxCoordinator, device: MaxDevice) -> None:
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.serial}_display_actual"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._device.display_actual is None and (last := await self.async_get_last_state()):
            if last.state in ("on", "off"):
                self._device.display_actual = last.state == "on"

    @property
    def is_on(self) -> bool | None:
        return self._device.display_actual

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_display(self._device, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_display(self._device, False)
