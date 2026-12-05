import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from rs4.server import make_app


@pytest.fixture
async def client():
    app = make_app(simulate=True)
    async with TestClient(TestServer(app)) as c:
        yield c


async def _until(ws, pred, timeout=5):
    async def loop():
        while True:
            m = json.loads((await ws.receive()).data)
            if pred(m):
                return m
    return await asyncio.wait_for(loop(), timeout)


async def test_state_and_attitude(client):
    ws = await client.ws_connect("/ws")
    m = await _until(ws, lambda m: m["t"] == "state" and m.get("att"))
    assert m["dry"] is True and m["max"] == 0.5


async def test_goto_moves_simulated_gimbal(client):
    ws = await client.ws_connect("/ws")
    await _until(ws, lambda m: m["t"] == "state" and m.get("connected"))
    await ws.send_str(json.dumps({"goto": {"pan": 30, "tilt": 0, "roll": 0, "time": 1}}))
    m = await _until(ws, lambda m: m["t"] == "state" and m.get("att") and abs(m["att"][0] - 30) < 1, timeout=8)
    assert m["att"][0] == pytest.approx(30, abs=1)


async def test_garbage_is_ignored(client):
    ws = await client.ws_connect("/ws")
    for junk in ("not json", "[1,2]", '{"pan":"x"}', '{"action":"rm -rf"}', '{"goto":{"pan":"a"}}'):
        await ws.send_str(junk)
    await _until(ws, lambda m: m["t"] == "state")
    assert not ws.closed


async def test_foreign_origin_rejected(client):
    resp = await client.get("/ws", headers={"Origin": "http://evil.example"})
    assert resp.status == 403


async def test_index_served_without_cache(client):
    resp = await client.get("/")
    assert resp.status == 200 and resp.headers["Cache-Control"] == "no-store"
    assert "RS4" in await resp.text()
    assert (await client.get("/js/main.js")).status == 200
