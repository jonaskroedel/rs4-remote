"""rs4 - control a DJI RS4 mini gimbal over Bluetooth LE, without the Ronin app.

Quick start::

    import asyncio, rs4

    async def main():
        async with rs4.Gimbal() as g:      # or rs4.Gimbal(simulate=True) without hardware
            await g.goto(pan=30, tilt=10)
            await g.photo()
    asyncio.run(main())

Command line: ``rs4 web`` starts the web UI, ``rs4 --help`` lists everything.
"""
from .errors import AttitudeUnavailable, DeviceNotFound, NotConnected, ProtocolError, Rs4Error
from .gimbal import Gimbal, SyncGimbal
from .protocol import ACTIONS, Attitude, CameraStatus, Frame
from .transport import BleTransport, SimulatedTransport

__version__ = "0.1.0"

__all__ = ["Gimbal", "SyncGimbal", "Attitude", "CameraStatus", "Frame", "ACTIONS", "BleTransport",
           "SimulatedTransport", "Rs4Error", "DeviceNotFound", "NotConnected", "AttitudeUnavailable",
           "ProtocolError", "__version__"]
