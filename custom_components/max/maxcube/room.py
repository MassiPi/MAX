from dataclasses import dataclass


@dataclass
class MaxRoom:
    """A room as configured in the Cube."""

    id: int
    name: str
    rf_address: str | None = None
