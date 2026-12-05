"""Smallest useful script: connect, look around, take a photo. Add simulate=True to run without hardware."""
import asyncio

import rs4


async def main():
    async with rs4.Gimbal() as g:
        await g.goto(pan=30, tilt=10, duration=2)
        print("now at", await g.wait_attitude())
        await g.photo()
        await g.center()


asyncio.run(main())
