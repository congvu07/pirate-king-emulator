"""Daily activity points (``modules/active.py``)."""

from __future__ import annotations

import time

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import active, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_closed_until_the_switch(world: World) -> None:
    s = await _character(world, 9501)
    with pytest.raises(RpcError):
        await call(s, "active.getActiveInfo")
    active.add_times(world, s.uid or 0, active.SAIL)  # ignored while closed


async def test_points_and_prizes(world: World) -> None:
    s = await _character(world, 9502)
    uid = s.uid or 0
    switch.open_switches(world, uid, [active.SWITCH_ACTIVE_DEGREE])
    info = await call(s, "active.getActiveInfo")
    assert info["point"] == 0 and info["prized_num"] == 0
    for _ in range(6):  # 5 sails earn 8 points; more change nothing
        active.add_times(world, uid, active.SAIL)
    active.add_times(world, uid, active.ASTRO_EXP)  # kept in va_active_info: 4 points
    info = await call(s, "active.getActiveInfo")
    assert info["sail_times"] == 5 and info["va_active_info"] == {"astro_exp_times": 1} and info["point"] == 12

    assert await call(s, "active.fetchPrize", 0) == "err"  # needs 20
    for kind in (active.COOK, active.SALARY):
        for _ in range(5):
            active.add_times(world, uid, kind)
    assert (await call(s, "active.getActiveInfo"))["point"] == 24
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    assert isinstance(await call(s, "active.fetchPrize", 0), dict)
    level = user.master_level(world, uid)
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) == belly + 400 * level
    assert await call(s, "active.fetchPrize", 0) == "err"  # once
    assert await call(s, "active.fetchPrize", 4) == "err"  # no bit for the fifth box

    world.database.update(active.TABLE, {"update_time": int(time.time()) - 2 * 86400}, [("uid", "=", uid)])
    info = await call(s, "active.getActiveInfo")  # a new day
    assert info["point"] == 0 and info["prized_num"] == 0 and info["va_active_info"] == {"astro_exp_times": 0}


async def test_features_add_points(world: World) -> None:
    s = await _character(world, 9503)
    uid = s.uid or 0
    switch.open_switches(world, uid, [active.SWITCH_ACTIVE_DEGREE])
    world.database.update(user.TABLE, {"last_salary_time": 0}, [("uid", "=", uid)])
    assert await call(s, "achievements.fetchSalary") == "ok"
    assert active.load(world, uid)["fetch_salary"] == 1
