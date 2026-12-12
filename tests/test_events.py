"""Event calls with nothing running now: holiday gifts, festival, lucky wheel."""

from __future__ import annotations

import time

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import status
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_daily_holiday_gifts(world: World) -> None:
    """🧪 The client's daily holiday gift: 5 gifts by online time, reset each game day."""
    s = await _character(world, 8601, name="Vivi")
    uid = s.uid or 0
    info = await call(s, "reward.getHolidaysInfo")
    assert info["va_rewardInfo"] == [] and info["accumulate_time"] == 0
    with pytest.raises(RpcError):
        await call(s, "reward.holidaysReward", 0)  # 10 minutes online needed
    event = status._holiday_event(world, int(time.time()))
    where = [("uid", "=", uid), ("id", "=", event)]
    world.database.update(status.HOLIDAY_TABLE, {"accumulate_time": 1300}, where)
    assert await call(s, "reward.holidaysReward", 0)
    assert await call(s, "reward.holidaysReward", 1)
    with pytest.raises(RpcError):
        await call(s, "reward.holidaysReward", 1)  # once each
    with pytest.raises(RpcError):
        await call(s, "reward.holidaysReward", 2)  # 30 minutes
    world.database.update("t_user", {"gold_num": 6000}, [("uid", "=", uid)])
    assert len(await call(s, "reward.allHolidaysReward")) == 3
    assert int(world.database.select_one("t_user", ["gold_num"], [("uid", "=", uid)])["gold_num"]) == 0
    with pytest.raises(RpcError):
        await call(s, "reward.allHolidaysReward")
    status.holidays_logoff(world, uid)
    row = world.database.select_one(status.HOLIDAY_TABLE, ["begin_time", "accumulate_time"], where)
    assert row is not None and int(row["begin_time"]) == 0 and int(row["accumulate_time"]) >= 1300
    assert status._holiday_event(world, int(time.time()) + 86400) != event  # a new day, new gifts


async def test_festival_and_lucky_wheel(world: World) -> None:
    s = await _character(world, 8602, name="Kaya")
    assert await call(s, "festival.getFestivalUserInfo") is False
    assert (await call(s, "luckypointer.getInfo"))["freetimes"] == 10


