"""The same without asyncio."""
import rs4

with rs4.SyncGimbal(simulate=True) as g:
    g.goto(pan=45, duration=1)
    print(g.attitude)
