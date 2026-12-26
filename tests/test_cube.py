import asyncio
from datetime import datetime, timedelta

import pytest

import fake_cube
from maxcube import MaxCube, MaxCubeDutyCycleError

pytestmark = pytest.mark.asyncio


async def _cube():
    srv, port = await fake_cube.start()
    cube = MaxCube("127.0.0.1", port)
    await cube.connect()
    return srv, cube


async def test_room_command_is_confirmed_on_every_device():
    srv, cube = await _cube()
    assert await cube.set_room_temperature_mode(1, 21.5, 1)
    assert {(d.mode, d.target_temperature) for d in cube.room_climate_devices(1)} == {(1, 21.5)}
    await cube.disconnect(); srv.close()


async def test_vacation():
    srv, cube = await _cube()
    until = (datetime.now() + timedelta(days=2)).replace(minute=30, second=0, microsecond=0)
    assert await cube.set_vacation(cube.room_leader(1), 16, until)
    assert all(d.vacation_until == until for d in cube.room_climate_devices(1))
    await cube.disconnect(); srv.close()


async def test_duty_cycle_queue():
    srv, cube = await _cube()
    cube.duty_wait_interval = 0.1
    fake_cube.ctl["duty_full"] = 2
    assert await cube.set_temperature_mode(cube.devices[0], 19.0, 1, confirm=False)
    fake_cube.ctl["duty_full"] = 99
    cube.duty_max_wait = 0.2
    with pytest.raises(MaxCubeDutyCycleError):
        await cube.set_temperature_mode(cube.devices[0], 19.0, 1, confirm=False)
    fake_cube.ctl["duty_full"] = 0
    await cube.disconnect(); srv.close()


async def test_reconnect():
    srv, cube = await _cube()
    await cube._conn.close()
    await cube.update()
    assert cube.connected
    await cube.disconnect(); srv.close()
