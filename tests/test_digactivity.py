"""Treasure digging (``modules/digactivity.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import digactivity, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_dig(world: World) -> None:
    s = await _character(world, 9501)
    uid = s.uid or 0
    world.database.update(user.TABLE, {"vip": 0}, [("uid", "=", uid)])
    assert await call(s, "digactivity.getInfo") == {"accumSpendGold": 0, "freeNum": 3, "leftNum": 10}  # VIP 0
    with pytest.raises(RpcError):
        await call(s, "digactivity.dig", digactivity.TYPE_GOLD, 1)  # level 60 needed
    world.database.update("t_hero", {"level": 60}, [("uid", "=", uid)])

    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    ret = await call(s, "digactivity.dig", digactivity.TYPE_GOLD, 4)  # 3 free, 1 paid
    assert ret["needGold"] == 50_000 and sum(ret["drop"].values()) >= 4 and ret["grid"]
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - 50_000
    info = await call(s, "digactivity.getInfo")
    assert info["freeNum"] == 0 and info["leftNum"] == 9
    with pytest.raises(RpcError):
        await call(s, "digactivity.dig", digactivity.TYPE_GOLD, 10)  # 9 left today
