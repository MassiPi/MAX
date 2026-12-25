from .device import MaxDevice


class MaxWindowShutter(MaxDevice):
    """Window contact."""

    def __init__(self) -> None:
        super().__init__()
        self.is_open = False

    def __str__(self) -> str:
        return self.describe("WINDOW", f"open={self.is_open}")
