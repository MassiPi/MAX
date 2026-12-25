"""Exceptions raised by the MAX! Cube client."""


class MaxCubeError(Exception):
    """Base class for every MAX! Cube error."""


class MaxCubeConnectionError(MaxCubeError):
    """The Cube cannot be reached, closed the socket or did not answer in time."""


class MaxCubeCommandError(MaxCubeError):
    """The Cube answered but refused/discarded the command."""


class MaxCubeDutyCycleError(MaxCubeCommandError):
    """The 1 % radio airtime budget (duty cycle) is exhausted: retry later."""


class MaxCubeOperationError(MaxCubeError):
    """A multi-step operation stopped half way.

    ``done`` lists the steps already applied, ``failed`` the step that failed
    and ``remaining`` what was not attempted, so the user knows the state.
    """

    def __init__(self, message: str, done: list[str], failed: str, remaining: list[str]) -> None:
        super().__init__(message)
        self.done, self.failed, self.remaining = done, failed, remaining
