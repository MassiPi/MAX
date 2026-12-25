from .device import MODE_NAMES, MaxDevice, ProgrammableMixin


class MaxThermostat(ProgrammableMixin, MaxDevice):
    """Radiator thermostat (basic and plus)."""

    def __init__(self) -> None:
        super().__init__()
        self.comfort_temperature: float | None = None
        self.eco_temperature: float | None = None
        self.max_temperature: float | None = None
        self.min_temperature: float | None = None
        self.valve_position: int | None = None
        self.target_temperature: float | None = None
        self.actual_temperature: float | None = None
        self.temperature_offset: float | None = None
        self.temperature_window_open: float | None = None
        self.window_open_duration: int | None = None
        self.boost_duration: int | None = None
        self.boost_value: int | None = None
        self.decalc_day: int | None = None
        self.decalc_time: int | None = None
        self.max_valve: int | None = None
        self.valve_offset: int | None = None
        self.mode: int | None = None
        self.panel_locked: int | None = None
        self.vacation_until = None  # datetime (local) when in vacation mode
        self.programme = {}

    def __str__(self) -> str:
        return self.describe(
            "THERMOSTAT",
            f"mode={MODE_NAMES.get(self.mode, self.mode)}",
            f"actual={self.actual_temperature}",
            f"target={self.target_temperature}",
            f"eco={self.eco_temperature}",
            f"comfort={self.comfort_temperature}",
            f"range=[{self.min_temperature},{self.max_temperature}]",
            f"valve={self.valve_position}",
        )
