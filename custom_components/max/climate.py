"""Climate entities: one per (wall) thermostat plus a whole-house Cube entity."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    PRESET_BOOST,
    PRESET_COMFORT,
    PRESET_ECO,
    PRESET_NONE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import ATTR_VACATION_UNTIL
from .coordinator import MaxConfigEntry, MaxCoordinator
from .entity import MaxEntity
from .maxcube.device import (
    MAX_DEVICE_MODE_AUTOMATIC,
    MAX_DEVICE_MODE_BOOST,
    MAX_DEVICE_MODE_MANUAL,
    MAX_DEVICE_MODE_VACATION,
    MaxDevice,
)

_LOGGER = logging.getLogger(__name__)

PRESET_ON = "on"
PRESET_WINDOW_OPEN = "window_open"

# Magic temperatures understood by the MAX! devices
OFF_TEMPERATURE = 4.5   # valve fully closed
ON_TEMPERATURE = 30.5   # valve fully open
MIN_TEMPERATURE = 5.0
MAX_TEMPERATURE = 30.0

HVAC_TO_MAX = {HVACMode.AUTO: MAX_DEVICE_MODE_AUTOMATIC, HVACMode.HEAT: MAX_DEVICE_MODE_MANUAL}

PRESET_VACATION = "vacation"
PRESETS = [PRESET_NONE, PRESET_COMFORT, PRESET_ECO, PRESET_WINDOW_OPEN, PRESET_ON, PRESET_BOOST]


async def async_setup_entry(
    hass: HomeAssistant, entry: MaxConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[ClimateEntity] = [MaxCubeClimate(coordinator, coordinator.cube)]
    entities += [MaxDeviceClimate(coordinator, d) for d in coordinator.cube.climate_devices()]
    async_add_entities(entities)


class _MaxClimateBase(MaxEntity, ClimateEntity):
    """Logic shared by the device and the Cube climate entities."""

    _attr_name = None
    _attr_icon = "mdi:thermostat"
    _attr_translation_key = "thermostat"
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.AUTO, HVACMode.HEAT]
    _attr_preset_modes = PRESETS
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 0.5
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.TURN_ON
    )

    def __init__(self, coordinator: MaxCoordinator, device: MaxDevice) -> None:
        super().__init__(coordinator, device)
        self._attr_unique_id = device.serial

    # ------------------------------------------------------------------ state
    @property
    def min_temp(self) -> float:
        # OFF_TEMPERATURE is valid for MAX! but not for HA: we use HVACMode.OFF.
        return max(self._device.min_temperature or MIN_TEMPERATURE, MIN_TEMPERATURE)

    @property
    def max_temp(self) -> float:
        return self._device.max_temperature or MAX_TEMPERATURE

    @property
    def hvac_mode(self) -> HVACMode:
        mode = self._device.mode
        if mode in (MAX_DEVICE_MODE_AUTOMATIC, MAX_DEVICE_MODE_BOOST):
            return HVACMode.AUTO
        if self._device.target_temperature == OFF_TEMPERATURE:
            return HVACMode.OFF
        return HVACMode.HEAT

    @property
    def native_target_temperature(self) -> float | None:
        temp = self._device.target_temperature
        if temp is None or not self.min_temp <= temp <= self.max_temp:
            return None
        return temp

    @property
    def preset_modes(self) -> list[str]:
        # "vacation" is shown only while active: it is set with max.set_vacation
        if self._device.mode == MAX_DEVICE_MODE_VACATION:
            return [*PRESETS, PRESET_VACATION]
        return PRESETS

    @property
    def extra_state_attributes(self) -> dict | None:
        until = getattr(self._device, "vacation_until", None)
        return {ATTR_VACATION_UNTIL: until.isoformat()} if until else None

    @property
    def preset_mode(self) -> str:
        dev = self._device
        if dev.mode == MAX_DEVICE_MODE_VACATION:
            return PRESET_VACATION
        if dev.mode == MAX_DEVICE_MODE_BOOST:
            return PRESET_BOOST
        temp = dev.target_temperature
        if temp is None or dev.mode == MAX_DEVICE_MODE_AUTOMATIC:
            return PRESET_NONE
        if temp == dev.comfort_temperature:
            return PRESET_COMFORT
        if temp == dev.eco_temperature:
            return PRESET_ECO
        if temp == ON_TEMPERATURE:
            return PRESET_ON
        if temp == getattr(dev, "temperature_window_open", None):
            return PRESET_WINDOW_OPEN
        return PRESET_NONE

    # --------------------------------------------------------------- commands
    async def _set(self, mode: int | None, temp: float | None) -> None:
        await self.coordinator.async_set_temperature(self._device, temp, mode)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.OFF:
            await self._set(MAX_DEVICE_MODE_MANUAL, OFF_TEMPERATURE)
        elif hvac_mode == HVACMode.HEAT:
            current = self._device.target_temperature
            if current is None or current < self.min_temp:
                current = self._device.comfort_temperature or self.min_temp
            await self._set(MAX_DEVICE_MODE_MANUAL, min(max(current, self.min_temp), self.max_temp))
        elif hvac_mode == HVACMode.AUTO:
            await self._set(MAX_DEVICE_MODE_AUTOMATIC, None)
        else:
            raise ServiceValidationError(f"Unsupported HVAC mode {hvac_mode}")

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.AUTO)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (temp := kwargs.get(ATTR_TEMPERATURE)) is None:
            raise ServiceValidationError(f"Missing '{ATTR_TEMPERATURE}'")
        hvac_mode = kwargs.get(ATTR_HVAC_MODE)
        if hvac_mode == HVACMode.OFF:
            await self.async_set_hvac_mode(HVACMode.OFF)
            return
        # Bug fix: an HA HVACMode string was passed straight to the radio encoder.
        # A new temperature without a mode means "manual at that temperature"
        # (in AUTO a temperature is only valid until the next programme switch).
        mode = HVAC_TO_MAX.get(hvac_mode, MAX_DEVICE_MODE_MANUAL)
        if mode == MAX_DEVICE_MODE_AUTOMATIC:
            mode = MAX_DEVICE_MODE_MANUAL
        await self._set(mode, float(temp))

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        dev = self._device
        if preset_mode == PRESET_VACATION:
            raise ServiceValidationError("Use the max.set_vacation action to start a vacation")
        if preset_mode == PRESET_NONE:
            await self._set(MAX_DEVICE_MODE_AUTOMATIC, None)
        elif preset_mode == PRESET_BOOST:
            await self._set(MAX_DEVICE_MODE_BOOST, dev.target_temperature or dev.comfort_temperature)
        else:
            temp = {
                PRESET_COMFORT: dev.comfort_temperature,
                PRESET_ECO: dev.eco_temperature,
                PRESET_ON: ON_TEMPERATURE,
                PRESET_WINDOW_OPEN: getattr(dev, "temperature_window_open", None),
            }.get(preset_mode)
            if not temp:
                raise ServiceValidationError(f"Preset {preset_mode} not available")
            await self._set(MAX_DEVICE_MODE_MANUAL, temp)


class MaxDeviceClimate(_MaxClimateBase):
    """A radiator or wall thermostat."""

    @property
    def native_current_temperature(self) -> float | None:
        return self._device.actual_temperature

    @property
    def hvac_action(self) -> HVACAction:
        if self._device.is_thermostat():
            valve = self._device.valve_position or 0
        else:  # wall thermostat: look at the radiators of its room
            valve = max(
                (
                    d.valve_position or 0
                    for d in self.coordinator.cube.devices_by_room(self._device.room_id)
                    if d.is_thermostat()
                ),
                default=0,
            )
        if valve > 0:
            return HVACAction.HEATING
        return HVACAction.OFF if self.hvac_mode == HVACMode.OFF else HVACAction.IDLE


class MaxCubeClimate(_MaxClimateBase):
    """Whole-house thermostat: commands are broadcast to every room by the Cube.

    The Cube itself has no temperature: comfort/eco/window values are the
    maximum among the thermostats (computed in the library).
    """

    @property
    def max_temp(self) -> float:
        return ON_TEMPERATURE
