"""Sensors: valve position, diagnostics of devices and Cube."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorEntityDescription, SensorStateClass
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import MaxConfigEntry, MaxCoordinator
from .entity import MaxEntity
from .maxcube.device import MaxDevice


@dataclass(frozen=True, kw_only=True)
class MaxSensorDescription(SensorEntityDescription):
    value_fn: Callable[[Any], Any]


VALVE = MaxSensorDescription(
    key="valve", translation_key="valve", icon="mdi:valve",
    native_unit_of_measurement=PERCENTAGE, state_class=SensorStateClass.MEASUREMENT,
    value_fn=lambda d: d.valve_position,
)
ROOM = MaxSensorDescription(
    key="room", translation_key="room", icon="mdi:door",
    entity_category=EntityCategory.DIAGNOSTIC, value_fn=lambda d: d.room_id,
)
RF = MaxSensorDescription(
    key="rf_address", translation_key="rf_address", icon="mdi:identifier",
    entity_category=EntityCategory.DIAGNOSTIC, value_fn=lambda d: d.rf_address,
)
CUBE_SENSORS = (
    MaxSensorDescription(
        key="duty_cycle", translation_key="duty_cycle", icon="mdi:chart-line",
        native_unit_of_measurement=PERCENTAGE, state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC, value_fn=lambda c: c.duty,
    ),
    MaxSensorDescription(
        key="free_memory_slots", translation_key="free_memory_slots", icon="mdi:memory",
        native_unit_of_measurement="slots", state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC, value_fn=lambda c: c.memory,
    ),
    RF,
    MaxSensorDescription(
        key="ip_address", translation_key="ip_address", icon="mdi:ip-network",
        entity_category=EntityCategory.DIAGNOSTIC, value_fn=lambda c: c.host,
    ),
    MaxSensorDescription(
        key="firmware", translation_key="firmware", icon="mdi:chip",
        entity_category=EntityCategory.DIAGNOSTIC, value_fn=lambda c: c.firmware_version,
    ),
    MaxSensorDescription(
        key="pending_commands", translation_key="pending_commands", icon="mdi:tray-full",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC, value_fn=lambda c: c.pending_commands,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: MaxConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    cube = coordinator.cube
    entities = [MaxSensor(coordinator, cube, d) for d in CUBE_SENSORS]
    for device in cube.devices:
        entities += [MaxSensor(coordinator, device, ROOM), MaxSensor(coordinator, device, RF)]
        if device.is_thermostat():
            entities.append(MaxSensor(coordinator, device, VALVE))
    async_add_entities(entities)


class MaxSensor(MaxEntity, SensorEntity):
    entity_description: MaxSensorDescription

    def __init__(self, coordinator: MaxCoordinator, device: MaxDevice, description: MaxSensorDescription) -> None:
        super().__init__(coordinator, device)
        self.entity_description = description
        self._attr_unique_id = f"{device.serial}_{description.key}"

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self._device)
