"""Ancient crystals (``modules/crystal.py``)."""

from __future__ import annotations

import time

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, crystal, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_closed_until_the_switch(world: World) -> None:
    s = await _character(world, 9701)
    with pytest.raises(RpcError):
        await call(s, "crystal.getInfo")


async def test_summon_raise_collect(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 9702)
    uid = s.uid or 0
    switch.open_switches(world, uid, [crystal.SWITCH_CRYSTAL])
    info = await call(s, "crystal.getInfo")
    assert info["last_crystal_times"] == 5 and info["crystal_id"] == 0
    with pytest.raises(RpcError):
        await call(s, "crystal.getResource")  # nothing summoned
    monkeypatch.setattr(crystal, "_sample", lambda weights: 101 if 101 in weights else 5)
    assert await call(s, "crystal.summon") == 101
    with pytest.raises(RpcError):
        await call(s, "crystal.summon")  # collect first
    world.database.update(user.TABLE, {"gold_num": 1000, "experience_num": 100000}, [("uid", "=", uid)])
    assert await call(s, "crystal.lvUp", 0) == {"result": "ok"}  # 2,500 experience
    assert await call(s, "crystal.lvUp", 1) == {"result": "ok"}  # 20 gold
    monkeypatch.setattr(crystal, "_sample", lambda weights: 2)
    assert await call(s, "crystal.lvUp", 1) == {"result": "err"}  # level 3 > 2: failed
    with pytest.raises(RpcError):
        await call(s, "crystal.lvUp", 0)  # raising is over
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    got = await call(s, "crystal.getResource")
    assert got["hero"] == [] and got["bag"]
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) == belly + 1000 * 16 * 2
    assert bag.Bag(world, uid).item_num_by_template(crystal.REWARD_ITEM) == 32
    info = crystal.load(world, uid)
    assert info["crystal_id"] == 0 and info["last_crystal_times"] == 4

    world.database.update(crystal.TABLE, {"summon_time": int(time.time()) - 3 * 86400}, [("uid", "=", uid)])
    assert crystal.load(world, uid)["last_crystal_times"] == 15
    assert crystal.load(world, uid)["last_crystal_times"] == 15  # read again: no second refill
