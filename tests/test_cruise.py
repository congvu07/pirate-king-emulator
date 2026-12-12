"""The mysterious sea and gem imprinting (``modules/cruise.py``)."""

from __future__ import annotations

import pytest
from test_exchange import _give
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import cruise, item, reward, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_walk_and_fork(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 9981)
    uid = s.uid or 0
    with pytest.raises(RpcError):
        await call(s, "cruise.cruiseInfo")
    switch.open_switches(world, uid, [cruise.SWITCH_CRUISE])
    info = await call(s, "cruise.cruiseInfo")
    assert info["free_dice_times"] == 5 and info["node_info"]["node"] == 1
    monkeypatch.setattr(cruise.random, "randint", lambda a, b: 3 if b == 6 else b)  # no questions
    got = await call(s, "cruise.throwDice")
    assert got["node"] == 4 and [n["node"] for n in got["node_info"]] == [2, 3, 4] and got["left_cruise"] == 0
    assert cruise.load(world, uid)["carved_stone"] == 25  # node 4's carving stones

    got = await call(s, "cruise.throwDice")  # 4 -> 5 -> 6, then the fork
    assert got["node"] == 6 and got["left_cruise"] == 1
    with pytest.raises(RpcError):
        await call(s, "cruise.throwDice")
    with pytest.raises(RpcError):
        await call(s, "cruise.chooseNode", 8)
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    got = await call(s, "cruise.chooseNode", 10)
    assert got["node"] == 10 and got["node_info"][0]["reward"]
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - 100
    assert cruise.load(world, uid)["carved_stone"] == 25 + 45

    got = await call(s, "cruise.reCruise", 2)
    assert got["num"] == 2 and got["node"] == 12


async def test_question_and_gold_throws(world: World) -> None:
    s = await _character(world, 9982)
    uid = s.uid or 0
    switch.open_switches(world, uid, [cruise.SWITCH_CRUISE])
    info = cruise.load(world, uid)
    info.update(free_dice_times=0, gold_dice_times=1)
    info["va_node_info"]["fortuitousId"] = 1
    cruise.save(world, uid, info)
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    assert await call(s, "cruise.answer", 1, 2) == {"ret": "ok"}
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) == belly + 50000
    with pytest.raises(RpcError):
        await call(s, "cruise.answer", 1, 2)
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    await call(s, "cruise.throwDice")
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - 100  # the last of 35
    with pytest.raises(RpcError):
        await call(s, "cruise.throwDice")


async def test_imprint(world: World) -> None:
    s = await _character(world, 9983)
    uid = s.uid or 0
    gem = _give(world, uid, 177020)
    assert await call(s, "gemimprint.materialsInfo") == {"carved_stone": 0}
    with pytest.raises(RpcError):
        await call(s, "gemimprint.gemImprint", gem)
    reward.give(world, uid, [{"type": reward.GEM_CARVED, "value": 60}])
    await call(s, "gemimprint.gemImprint", gem)
    row = item.get(world, gem)
    assert row is not None and row["va_item_text"]["gem_imprint_lv"] == 1
    assert cruise.load(world, uid)["carved_stone"] == 10
