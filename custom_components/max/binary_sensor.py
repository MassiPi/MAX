"""Binary sensors: window contacts, low battery, link error."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import MaxConfigEntry, MaxCoordinator
from .entity import MaxEntity
from .maxcube.device import MaxDevice


@dataclass(frozen=True, kw_only=True)
class MaxBinaryDescription(BinarySensorEntityDescription):
    is_on_fn: Callable[[MaxDevice], bool | None]
    always_available: bool = False


SHUTTER = MaxBinaryDescription(
    key="shutter", translation_key="shutter", device_class=BinarySensorDeviceClass.WINDOW,
    is_on_fn=lambda d: d.is_open,
)
BATTERY = MaxBinaryDescription(
    key="battery", translation_key="battery", device_class=BinarySensorDeviceClass.BATTERY,
    entity_category=EntityCategory.DIAGNOSTIC, always_available=True,
    is_on_fn=lambda d: None if d.battery is None else d.battery == 1,
)
LINK = MaxBinaryDescription(
    key="link_error", translation_key="link_error", device_class=BinarySensorDeviceClass.PROBLEM,
    entity_category=EntityCategory.DIAGNOSTIC, always_available=True,
    is_on_fn=lambda d: None if d.link_error is None else d.link_error == 1,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: MaxConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [MaxCubeConnected(coordinator)]
    for device in coordinator.cube.devices:
        entities += [MaxBinarySensor(coordinator, device, BATTERY), MaxBinarySensor(coordinator, device, LINK)]
        if device.is_windowshutter():
            entities.append(MaxBinarySensor(coordinator, device, SHUTTER))
    async_add_entities(entities)


class MaxBinarySensor(MaxEntity, BinarySensorEntity):
    entity_description: MaxBinaryDescription

    def __init__(self, coordinator: MaxCoordinator, device: MaxDevice, description: MaxBinaryDescription) -> None:
        super().__init__(coordinator, device)
        self.entity_description = description
        self._attr_unique_id = f"{device.serial}_{description.key}"

    @property
    def available(self) -> bool:
        # The link-error and battery sensors must stay visible exactly when the
        # device has a radio problem.
        if self.entity_description.always_available:
            return self.coordinator.last_update_success
        return super().available

    @property
    def is_on(self) -> bool | None:
        return self.entity_description.is_on_fn(self._device)


class MaxCubeConnected(MaxEntity, BinarySensorEntity):
    """TCP connection to the Cube is open."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "connected"

    def __init__(self, coordinator: MaxCoordinator) -> None:
        super().__init__(coordinator, coordinator.cube)
        self._attr_unique_id = f"{coordinator.cube.serial}_connected"

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.cube.connected
