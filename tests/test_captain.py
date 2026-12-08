"""The captain's room (``modules/captain.py``)."""

from __future__ import annotations

import random

from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import captain, sailboat, switch, user
from pirate_king_server.util import days_between
from pirate_king_server.world import World


async def test_sailing(world: World) -> None:
    s = await _character(world, 7801, name="Navigator")
    uid = s.uid
    assert uid is not None
    switch.open_switches(world, uid, [sailboat.SWITCH_BOAT])
    await call(s, "sailboat.openNewCabin", sailboat.CAPTAIN_ROOM)
    await call(s, "sailboat.openNewCabin", sailboat.SAILOR_01)
    info = await call(s, "captain.getUserCaptainInfo")
    assert info["sail_times"] == 30 and info["va_sail_info"] == {"question_ids": {}}

    switch.open_switches(world, uid, [captain.SWITCH_SAIL])
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    random.seed(3)
    result = await call(s, "captain.sail")
    # 240 × captain's room 1 + 50 × sailor room 1, no trade room, no festival running now.
    assert result["belly"] == 290
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) >= belly + 290
    assert (await call(s, "captain.getUserCaptainInfo"))["sail_times"] == 29

    # Questions met at sea are answered once.
    row = captain.load(world, uid)
    row["va_sail_info"]["question_ids"] = {0: 1}
    captain.save(world, row)
    assert await call(s, "captain.answer", 1, 1, 0) == "ok"  # choice 1 of question 1: 10 gold
    assert captain.load(world, uid)["va_sail_info"]["question_ids"] == {}

    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    paid = await call(s, "captain.sailByGold")
    assert paid["belly"] == 290
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - 1 + paid["gold"]


def test_sails_come_back_daily() -> None:
    day = 86400
    now = 1_700_000_000
    assert days_between(now - 3 * day, 14400, now) == 3
    assert days_between(now, 14400, now) == 0
