"""Exceptions raised by the SDK."""


class Rs4Error(Exception):
    """Base class for all errors raised by this package."""


class DeviceNotFound(Rs4Error):
    """No gimbal could be found (scan and known-device lookup both failed)."""


class NotConnected(Rs4Error):
    """The operation needs a connected gimbal."""


class AttitudeUnavailable(Rs4Error):
    """The gimbal has not reported its attitude yet (it sends one packet per second)."""


class ProtocolError(Rs4Error):
    """A frame could not be built or parsed."""
