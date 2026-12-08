"""Idle training, "Tu luyện" (``modules/practice.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import hero, practice, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_practice(world: World) -> None:
    s = await _character(world, 7971)
    uid = s.uid or 0
    with pytest.raises(RpcError):
        await call(s, "practice.getUserPracticeInfo")  # switch 14 not open
    assert (await call(s, "user.getUser"))["practice_last_time"] == -1
    switch.open_switches(world, uid, [switch.PRACTISE])
    level = user.master_level(world, uid)

    first = await call(s, "practice.getUserPracticeInfo")
    full = level * practice.MINUTE_EXP * practice.EIGHT_HOURS_MIN  # a new row starts with 8 hours done
    assert first["totalExp"] == full and first["open_full_day"] == 0

    before = int(hero.master_row(world, uid)["all_exp"])
    got = await call(s, "practice.fetchExp")
    assert int(hero.master_row(world, uid)["all_exp"]) == before + full and got["lv"] >= level
    assert (await call(s, "practice.getUserPracticeInfo"))["totalExp"] == 0
    assert (await call(s, "user.getUser"))["practice_last_time"] == practice.NORMAL_MODE_TIME

    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    assert await call(s, "practice.accelerateByTimes", 3) == 3  # 0 + 1 + 2 gold
    info = await call(s, "practice.getUserPracticeInfo")
    lv = int(info["lv"])
    assert info["acc_times"] == 3 and info["totalExp"] == 3 * practice.MINUTE_EXP * lv * practice.HALF_HOUR_MIN
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - 3
    assert (await call(s, "user.getUser"))["practice_last_time"] == practice.NORMAL_MODE_TIME - 3 * practice.ACC_TIME

    await call(s, "practice.openVipFullDayMode")  # VIP 9: 100 gold for 12 hours
    assert (await call(s, "practice.getUserPracticeInfo"))["open_full_day"] == 1
    assert (await call(s, "user.getUser"))["practice_last_time"] == practice.HALF_DAY_TIME
