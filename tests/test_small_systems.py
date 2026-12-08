"""Elves, deposit plan, prestige roll and the small login answers."""

from __future__ import annotations

import time

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import elves, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World

DAY = 86400


def _gold(world: World, uid: int) -> int:
    return int(user.get_fields(world, uid, ["gold_num"])["gold_num"])


def _set_gold(world: World, uid: int, gold: int) -> None:
    world.database.update("t_user", {"gold_num": gold}, [("uid", "=", uid)])


async def test_login_answers(world: World) -> None:
    s = await _character(world, 7931)
    assert await call(s, "user.isGetPayReward") == {"is_pay": 0, "reward": 0}
    assert await call(s, "user.getSecondPayInfo") == {"is_getreward": 1}
    assert await call(s, "boss.getBossOffset") == 0


async def test_elves(world: World) -> None:
    s = await _character(world, 7932)
    uid = s.uid or 0
    info = await call(s, "elves.get")
    assert info["model_level"] == 1 and info["exp"] == 0 and info["va_elves"] == {}
    _set_gold(world, uid, 1000)
    assert await call(s, "elves.icsTime", 1) == "ok"
    assert _gold(world, uid) == 1000 - 400
    end = (await call(s, "elves.get"))["va_elves"][1]
    assert abs(end - (int(time.time()) + 10 * DAY)) < 5
    # Three days later: 3 days of elf 1's 40 experience.
    now = int(time.time())
    row = elves.load(world, uid, now)
    row["exp_compute_time"] = now - 3 * DAY
    elves.save(world, row)
    assert (await call(s, "elves.get"))["exp"] == 120
    with pytest.raises(RpcError):
        await call(s, "elves.setModelLevel", 2)  # level 2 needs 1800 experience
    with pytest.raises(RpcError):
        await call(s, "elves.icsAll", [1, 2])  # every kind at once
    _set_gold(world, uid, 0)
    with pytest.raises(RpcError):
        await call(s, "elves.icsTime", 2)


async def test_deposit_plan(world: World) -> None:
    s = await _character(world, 7933)
    uid = s.uid or 0
    assert await call(s, "depositPlan.getDepositPlanInfo") == []
    world.database.update("t_user", {"vip": 1, "gold_num": 1000}, [("uid", "=", uid)])
    with pytest.raises(RpcError):
        await call(s, "depositPlan.buyDepositPlan", 2, 1)  # VIP 3
    await call(s, "depositPlan.buyDepositPlan", 1, 2)
    assert _gold(world, uid) == 1000 - 600
    await call(s, "depositPlan.receivePrize", 0)  # day 0: 120 per plan
    assert _gold(world, uid) == 400 + 240
    await call(s, "depositPlan.receivePrize", 0)  # nothing new
    assert _gold(world, uid) == 640
    info = await call(s, "depositPlan.getDepositPlanInfo")
    info[0]["time"] -= 11 * DAY
    world.database.update("t_deposit_plan", {"va_info": info}, [("uid", "=", uid)])
    await call(s, "depositPlan.receivePrize", 0)  # days 5 and 10: 60 + 60 per plan
    assert _gold(world, uid) == 640 + 240
    assert (await call(s, "depositPlan.getDepositPlanInfo"))[0]["reward"] == 3


async def test_prestige_roll(world: World) -> None:
    s = await _character(world, 7934)
    uid = s.uid or 0
    assert await call(s, "rollprestige.getInitInfo") == {"freecount": 10, "count": 100, "areaid": 0}
    with pytest.raises(RpcError):
        await call(s, "rollprestige.recievePrestige", 10000)  # nothing rolled
    rolled = await call(s, "rollprestige.start")
    assert rolled["freecount"] == 9 and rolled["costgold"] == 0 and 1 <= rolled["areaid"] <= 8
    before = int(user.get_fields(world, uid, ["prestige_num"])["prestige_num"])
    got = await call(s, "rollprestige.recievePrestige", 10000)
    assert got["prestige"] in (150, 160, 180, 200, 230, 260, 300, 400) and got["areaid"] == 0
    assert int(user.get_fields(world, uid, ["prestige_num"])["prestige_num"]) == before + got["prestige"]
    _set_gold(world, uid, 1000)
    result = await call(s, "rollprestige.batch", 10000, 10)  # 9 free + 1 at 500 gold
    assert result["freecount"] == 0 and result["count"] == 99 and result["costgold"] == 500
    assert _gold(world, uid) == 500
    with pytest.raises(RpcError):
        await call(s, "rollprestige.batch", 40000, 1)  # 500 + 2500 gold
