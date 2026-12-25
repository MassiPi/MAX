"""Configuration numbers of radiator and wall thermostats."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import (
    MaxConfigEntry,
    MaxCoordinator,
    current_temp_config,
    current_valve_config,
)
from .entity import MaxEntity
from .maxcube.device import MaxDevice


@dataclass(frozen=True, kw_only=True)
class MaxNumberDescription(NumberEntityDescription):
    """``param`` is the keyword of MaxCube.set_temp_config / set_valve_config."""

    param: str
    group: str  # "temp" or "valve"


def _temp(key: str, param: str, icon: str, lo: float = 4.5, hi: float = 30.5) -> MaxNumberDescription:
    return MaxNumberDescription(
        key=key, translation_key=key, param=param, group="temp", icon=icon,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        native_min_value=lo, native_max_value=hi, native_step=0.5,
    )


COMMON_TEMP = (
    _temp("comfort_temperature", "comfortTemp", "mdi:thermometer"),
    _temp("eco_temperature", "ecoTemp", "mdi:leaf"),
    _temp("max_temperature", "maxTemp", "mdi:thermometer-high"),
    _temp("min_temperature", "minTemp", "mdi:thermometer-low"),
)
RADIATOR_TEMP = (
    _temp("temperature_offset", "offsetTemp", "mdi:thermometer-lines", -3.5, 3.5),
    _temp("temperature_window_open", "windowTemp", "mdi:window-open-variant"),
    MaxNumberDescription(
        key="window_open_duration", translation_key="window_open_duration",
        param="windowDuration", group="temp", icon="mdi:timer-outline",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        native_min_value=0, native_max_value=60, native_step=5,
    ),
)
RADIATOR_VALVE = (
    MaxNumberDescription(
        key="boost_value", translation_key="boost_value", param="boostValve", group="valve",
        icon="mdi:valve-open", native_unit_of_measurement=PERCENTAGE,
        native_min_value=0, native_max_value=100, native_step=5,
    ),
    MaxNumberDescription(
        key="max_valve", translation_key="max_valve", param="maxValve", group="valve",
        icon="mdi:valve", native_unit_of_measurement=PERCENTAGE,
        native_min_value=0, native_max_value=100, native_step=1,
    ),
    MaxNumberDescription(
        key="valve_offset", translation_key="valve_offset", param="valveOffset", group="valve",
        icon="mdi:tune-vertical", native_unit_of_measurement=PERCENTAGE,
        native_min_value=0, native_max_value=100, native_step=1,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: MaxConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[MaxNumber] = []
    for device in coordinator.cube.devices:
        if device.is_thermostat():
            descriptions = COMMON_TEMP + RADIATOR_TEMP + RADIATOR_VALVE
        elif device.is_wallthermostat():
            descriptions = COMMON_TEMP
        else:
            continue
        entities += [MaxNumber(coordinator, device, d) for d in descriptions]
    async_add_entities(entities)


class MaxNumber(MaxEntity, NumberEntity):
    """One configuration value; writing re-sends the whole config block."""

    entity_description: MaxNumberDescription
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: MaxCoordinator, device: MaxDevice, description: MaxNumberDescription) -> None:
        super().__init__(coordinator, device)
        self.entity_description = description
        # unique_id kept identical to the previous version ("window_open_temp" too)
        key = "window_open_temp" if description.key == "temperature_window_open" else description.key
        self._attr_unique_id = f"{device.serial}_{key}"

    @property
    def native_value(self) -> float | None:
        return getattr(self._device, self.entity_description.key, None)

    async def async_set_native_value(self, value: float) -> None:
        desc = self.entity_description
        if desc.group == "temp":
            values = current_temp_config(self._device)
            values[desc.param] = int(value) if desc.param == "windowDuration" else float(value)
            await self.coordinator.async_set_temp_config(self._device, **values)
        else:
            values = current_valve_config(self._device)
            values[desc.param] = int(value)
            await self.coordinator.async_set_valve_config(self._device, **values)
