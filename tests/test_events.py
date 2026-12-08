"""Event calls with nothing running now: holiday gifts, festival, lucky wheel."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import status
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_no_event_runs(world: World) -> None:
    s = await _character(world, 8601, name="Vivi")
    assert (await call(s, "reward.getHolidaysInfo"))["va_rewardInfo"] == []
    with pytest.raises(RpcError):
        await call(s, "reward.holidaysReward", 0)
    with pytest.raises(RpcError):
        await call(s, "reward.allHolidaysReward")
    assert await call(s, "festival.getFestivalUserInfo") is False
    assert (await call(s, "luckypointer.getInfo"))["freetimes"] == 10


async def test_holiday_gift_while_running(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 8602, name="Kaya")
    monkeypatch.setattr(status, "_holiday_event", lambda world, now: 1)
    got = await call(s, "reward.holidaysReward", 0)
    assert got
    with pytest.raises(RpcError):
        await call(s, "reward.holidaysReward", 0)  # once each
    rest = await call(s, "reward.allHolidaysReward")
    assert len(rest) == 4
