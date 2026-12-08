"""Sign-in and online gold rewards (``modules/reward.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import hero, reward, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def _field(world: World, uid: int, name: str) -> int:
    return int(user.get_fields(world, uid, [name])[name])


async def test_sign_in(world: World) -> None:
    s = await _character(world, 7998, name="Chopper")
    uid = s.uid or 0
    info = await call(s, "reward.getSignInfo")
    assert info["ret"] == "ok" and info["res"]["step"] == 7
    assert (await call(s, "reward.sign", 2))["ret"] == "step"  # after step 7 comes step 1
    gold, prestige = _field(world, uid, "gold_num"), _field(world, uid, "prestige_num")
    signed = await call(s, "reward.sign", 1)  # reward 9: 200 × level belly, 50 prestige, 5 gold
    assert signed["ret"] == "ok" and signed["reward"]["gold"] == 5 and signed["reward"]["prestige"] == 50
    assert _field(world, uid, "gold_num") == gold + 5 and _field(world, uid, "prestige_num") == prestige + 50
    assert signed["reward"]["belly"] == 200 * user.master_level(world, uid)
    assert (await call(s, "reward.sign", 2))["ret"] == "signed"

    # Signed yesterday at step 1: today is step 2; two days ago: back to 1.
    row = reward.sign_row(world, uid)
    world.database.update(reward.SIGN_TABLE, {"sign_time": row["sign_time"] - 86400}, [("uid", "=", uid)])
    assert (await call(s, "reward.sign", 2))["ret"] == "ok"
    world.database.update(reward.SIGN_TABLE, {"sign_time": row["sign_time"] - 3 * 86400}, [("uid", "=", uid)])
    assert (await call(s, "reward.sign", 3))["ret"] == "step"
    assert (await call(s, "reward.sign", 1))["ret"] == "ok"

    with pytest.raises(RpcError):
        await call(s, "reward.signUpgrade")  # table 2 needs level 80
    master = hero.master_row(world, uid)
    master["level"] = 80
    hero.save(world, master)
    upgraded = await call(s, "reward.signUpgrade")
    assert upgraded["res"]["id"] == 2 and upgraded["res"]["step"] == 7


async def test_online_gold(world: World) -> None:
    s = await _character(world, 7999, name="Jinbe")
    uid = s.uid or 0
    gold = _field(world, uid, "gold_num")
    got = await call(s, "reward.getRewardGold")
    assert got["ret"] == "ok" and got["res"]["gold_num"] == gold + 100000
    assert (await call(s, "reward.getRewardGold"))["ret"] == "rewarded"
    assert (await call(s, "reward.getRewardGoldInfo"))["res"]["step"] == 1


async def test_daily_sign(world: World) -> None:
    s = await _character(world, 8001, name="Vivi")
    uid = s.uid or 0
    assert await call(s, "reward.dailySign") == "ok"
    assert await call(s, "reward.dailySign") == "ok"  # once a day
    info = await call(s, "reward.getDailySignInfo")
    assert len(info["va_signInfo"]["sign"]) == 1 and info["used_fill_sign_times"] == 0
    world.database.update("t_user", {"gold_num": 60}, [("uid", "=", uid)])
    assert await call(s, "reward.dailyFillSign", "20261201") == "ok"
    assert _field(world, uid, "gold_num") == 10
    info = await call(s, "reward.getDailySignInfo")
    assert len(info["va_signInfo"]["sign"]) == 2 and info["used_fill_sign_times"] == 1
    with pytest.raises(RpcError):
        await call(s, "reward.dailySignReward", 2, 5)  # every event in the data has ended
