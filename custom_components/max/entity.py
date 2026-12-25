"""Base entity shared by every MAX! platform."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import MaxCoordinator
from .maxcube.device import MaxDevice


class MaxEntity(CoordinatorEntity[MaxCoordinator]):
    """Coordinator entity bound to one MAX! device (or the Cube)."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: MaxCoordinator, device: MaxDevice) -> None:
        super().__init__(coordinator)
        self._device = device
        cube = coordinator.cube
        extra: dict = {}
        if device.is_cube():
            extra["sw_version"] = cube.firmware_version
        else:
            # The Cube device is registered in async_setup_entry before the
            # platforms, so its registry id is always available here.
            extra["via_device_id"] = coordinator.cube_device_id
            room = cube.room_by_id(device.room_id) if device.room_id is not None else None
            if room is not None:
                extra["suggested_area"] = room.name
        # All fields passed to the constructor: setting keys afterwards is deprecated.
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.serial)},
            serial_number=device.serial,
            name=device.name,
            manufacturer="eQ-3",
            # Bug fix: the model was hard coded per platform, so the last platform
            # loaded overwrote it (e.g. a wall thermostat shown as "Radiator").
            model=device.model,
            **extra,
        )
