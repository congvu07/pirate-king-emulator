"""Shadow souls (``modules/soul.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import hero, soul, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def _field(world: World, uid: int, name: str) -> int:
    return int(user.get_fields(world, uid, [name])[name])


async def test_souls(world: World) -> None:
    s = await _character(world, 8002, name="Kaya")
    uid = s.uid or 0
    with pytest.raises(RpcError):
        await call(s, "soul.get")
    switch.open_switches(world, uid, [soul.SWITCH_SOUL])
    master = hero.master_row(world, uid)
    master["level"] = 80  # 5 + (80 - 70) / 5 = 7 belly gatherings a day
    hero.save(world, master)
    assert soul.belly_creates(world, uid) == 7
    info = await call(s, "soul.get")
    assert info["res"]["va_soul"] == [] and info["belly_cfg"] == 100000

    world.database.update("t_user", {"belly_num": 1_000_000, "gold_num": 100, "vip": 0}, [("uid", "=", uid)])
    made = await call(s, "soul.create", soul.CREATE_BELLY)
    slots = made["va_soul"]
    assert len(slots) == 10 and all(1 <= x["num"] <= 8 and x["type"] in ("blue", "purple") for x in slots)
    assert _field(world, uid, "belly_num") == 900_000
    with pytest.raises(RpcError):
        await call(s, "soul.create", soul.CREATE_GOLD)  # harvest first

    grown = await call(s, "soul.grow", 2)  # 15 gold, +1..8, capped at 20
    assert all(x["num"] <= 20 for x in grown["va_soul"]) and _field(world, uid, "gold_num") == 85
    total = {"blue": 0, "purple": 0}
    for x in grown["va_soul"]:
        total[x["type"]] += x["num"]
    harvested = await call(s, "soul.harvest")
    assert harvested["blue"] == total["blue"] and harvested["purple"] == total["purple"]

    assert await call(s, "soul.convert", 2) == "ok"
    row = soul.load(world, uid)
    assert row["purple"] == total["purple"] + 2 and row["blue"] == total["blue"] - 2

    assert await call(s, "soul.create", soul.CREATE_GOLD)  # 5 gold (no free gathering at VIP 0)
    assert _field(world, uid, "gold_num") == 80
    await call(s, "soul.harvest")
    auto = await call(s, "soul.automatic", 1, 1)  # the 6 belly gatherings left
    assert auto["count"] == 6 and auto["costbelly"] == 6 * (100000 + 25000)
