from .device import MODE_NAMES, MaxDevice, ProgrammableMixin


class MaxWallThermostat(ProgrammableMixin, MaxDevice):
    """Wall mounted thermostat."""

    def __init__(self) -> None:
        super().__init__()
        self.comfort_temperature: float | None = None
        self.eco_temperature: float | None = None
        self.max_temperature: float | None = None
        self.min_temperature: float | None = None
        self.actual_temperature: float | None = None
        self.target_temperature: float | None = None
        # Not stored by the wall thermostat: copied from a radiator in the same room.
        self.temperature_window_open: float | None = None
        self.mode: int | None = None
        self.panel_locked: int | None = None
        self.vacation_until = None  # datetime (local) when in vacation mode
        # Display shows the measured (True) or the target (False) temperature.
        # Not reported by the Cube: last value written (restored by HA).
        self.display_actual: bool | None = None
        self.programme = {}

    def __str__(self) -> str:
        return self.describe(
            "WALLTHERMO",
            f"mode={MODE_NAMES.get(self.mode, self.mode)}",
            f"actual={self.actual_temperature}",
            f"target={self.target_temperature}",
        )
