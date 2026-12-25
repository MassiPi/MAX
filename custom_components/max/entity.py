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
        info = DeviceInfo(
            identifiers={(DOMAIN, device.serial)},
            serial_number=device.serial,
            name=device.name,
            manufacturer="eQ-3",
            # Bug fix: the model was hard coded per platform, so the last platform
            # loaded overwrote it (e.g. a wall thermostat shown as "Radiator").
            model=device.model,
        )
        if device.is_cube():
            info["sw_version"] = cube.firmware_version
        else:
            # via_device by identifier: no need to look up the registry id, which
            # was still None on the very first setup.
            info["via_device"] = (DOMAIN, cube.serial)
            room = cube.room_by_id(device.room_id) if device.room_id is not None else None
            if room is not None:
                info["suggested_area"] = room.name
        self._attr_device_info = info
