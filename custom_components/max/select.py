"""Configuration selects of radiator thermostats (boost duration, decalcification)."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import MaxConfigEntry, MaxCoordinator, current_valve_config
from .entity import MaxEntity
from .maxcube.device import MaxDevice
from .maxcube.protocol import BOOST_DURATION_CODES, PROTOCOL_DAYS

BOOST_DURATIONS = [str(m) for m in BOOST_DURATION_CODES]  # "0" ... "30", "60"
DECALC_DAYS = list(PROTOCOL_DAYS)                          # protocol order: 0 = Saturday
DECALC_HOURS = [f"{h:02d}:00" for h in range(24)]


@dataclass(frozen=True, kw_only=True)
class MaxSelectDescription(SelectEntityDescription):
    param: str


SELECTS = (
    MaxSelectDescription(key="boost_duration", translation_key="boost_duration",
                         icon="mdi:timer-outline", options=BOOST_DURATIONS, param="boostDuration"),
    MaxSelectDescription(key="decalc_day", translation_key="decalc_day",
                         icon="mdi:calendar", options=DECALC_DAYS, param="decalcDay"),
    MaxSelectDescription(key="decalc_time", translation_key="decalc_time",
                         icon="mdi:clock-outline", options=DECALC_HOURS, param="decalcTime"),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: MaxConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    cube = coordinator.cube
    entities: list[MaxSelect] = [
        MaxSelect(coordinator, device, description)
        for device in cube.devices
        if device.is_thermostat()
        for description in SELECTS
    ]
    async_add_entities(entities)


class MaxSelect(MaxEntity, SelectEntity):
    entity_description: MaxSelectDescription
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: MaxCoordinator, device: MaxDevice, description: MaxSelectDescription) -> None:
        super().__init__(coordinator, device)
        self.entity_description = description
        self._attr_unique_id = f"{device.serial}_{description.key}"

    def _value(self):
        return getattr(self._device, self.entity_description.key, None)

    @property
    def current_option(self) -> str | None:
        value = self._value()
        if value is None:
            return None
        key = self.entity_description.key
        if key == "boost_duration":
            option = str(int(value))
            return option if option in BOOST_DURATIONS else None
        if key == "decalc_day":
            return DECALC_DAYS[value] if 0 <= value < 7 else None
        return f"{value:02d}:00" if 0 <= value <= 23 else None

    def _to_value(self, option: str) -> int:
        key = self.entity_description.key
        if key == "boost_duration":
            return int(option)
        if key == "decalc_day":
            return DECALC_DAYS.index(option)
        return int(option.split(":")[0])

    async def async_select_option(self, option: str) -> None:
        value = self._to_value(option)
        values = current_valve_config(self._device)
        values[self.entity_description.param] = value
        await self.coordinator.async_set_valve_config(self._device, **values)
