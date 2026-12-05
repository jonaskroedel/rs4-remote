"""Slow pan sweep with the virtual stick, then back to the start. Works with --simulate."""
import asyncio
import sys

import rs4


async def main():
    async with rs4.Gimbal(simulate="--simulate" in sys.argv) as g:
        start = await g.wait_attitude()
        await g.move(pan=0.2, seconds=3)
        await g.move(pan=-0.2, seconds=3)
        await g.goto(pan=start.pan, tilt=start.tilt)


asyncio.run(main())
