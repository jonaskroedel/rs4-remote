import asyncio

import pytest

import rs4


@pytest.fixture
async def gimbal():
    t = rs4.SimulatedTransport(telemetry_hz=20)
    g = rs4.Gimbal(transport=t)
    await g.connect()
    yield g
    await g.close()


async def test_attitude_arrives(gimbal):
    att = await gimbal.wait_attitude()
    assert att.as_tuple() == (0.0, 0.0, 0.0)


async def test_move_changes_pan_and_ends_neutral(gimbal):
    await gimbal.move(pan=0.5, seconds=1.0)
    await asyncio.sleep(0.2)
    assert gimbal.attitude.pan > 5
    assert gimbal.transport.sticks == (1024, 1024, 1024)


async def test_speed_is_capped(gimbal):
    gimbal.set_velocity(pan=1.0)
    await asyncio.sleep(0.5)
    assert max(gimbal.last_sticks) <= 1024 + round(0.5 * 660)


async def test_deadman_stops_after_silence(gimbal):
    gimbal.set_velocity(pan=0.5)
    await asyncio.sleep(1.2)  # no refresh
    assert gimbal.transport.sticks == (1024, 1024, 1024)


async def test_goto_waits_and_arrives(gimbal):
    await gimbal.goto(pan=40, tilt=10, duration=1)
    await asyncio.sleep(0.2)
    att = gimbal.attitude
    assert abs(att.pan - 40) < 1 and abs(att.tilt - 10) < 1


async def test_goto_keeps_unspecified_axes(gimbal):
    await gimbal.goto(tilt=20, duration=1)
    await gimbal.goto(pan=10, duration=1)
    await asyncio.sleep(0.2)
    assert abs(gimbal.attitude.tilt - 20) < 1


async def test_goto_needs_an_axis(gimbal):
    with pytest.raises(ValueError):
        await gimbal.goto()


async def test_recording_status(gimbal):
    await gimbal.start_recording()
    await asyncio.sleep(0.3)
    assert gimbal.camera.recording
    await gimbal.stop_recording()
    await asyncio.sleep(0.3)
    assert not gimbal.camera.recording


async def test_commands_need_connection():
    g = rs4.Gimbal(simulate=True)
    with pytest.raises(rs4.NotConnected):
        await g.center()


def test_sync_wrapper():
    with rs4.SyncGimbal(simulate=True) as g:
        g.goto(pan=20, duration=1)
        import time
        time.sleep(0.3)
        assert g.attitude is not None
