"""Async client for the eQ-3 / ELV MAX! Cube LAN gateway.

The package does not depend on Home Assistant: it only uses the standard
library, so it can be reused and tested on its own.
"""

from .cube import MaxCube
from .discovery import DiscoveredCube, async_discover
from .exceptions import (
    MaxCubeCommandError,
    MaxCubeConnectionError,
    MaxCubeDutyCycleError,
    MaxCubeError,
    MaxCubeOperationError,
)
from .topology import TopologyError

__all__ = [
    "DiscoveredCube",
    "MaxCube",
    "MaxCubeCommandError",
    "MaxCubeConnectionError",
    "MaxCubeDutyCycleError",
    "MaxCubeError",
    "MaxCubeOperationError",
    "TopologyError",
    "async_discover",
]
