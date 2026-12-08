"""The kitchen (``modules/kitchen.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import kitchen, sailboat, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def _field(world: World, uid: int, name: str) -> int:
    return int(user.get_fields(world, uid, [name])[name])


async def test_kitchen(world: World) -> None:
    s = await _character(world, 7971)
    uid = s.uid or 0
    with pytest.raises(RpcError):
        await call(s, "kitchen.getUserKitchenInfo")  # not open
    switch.open_switches(world, uid, [sailboat.SWITCH_BOAT, kitchen.SWITCH_KITCHEN])
    await call(s, "sailboat.openNewCabin", sailboat.KITCHEN)
    info = await call(s, "kitchen.getUserKitchenInfo")
    assert info["lv"] == 1 and info["cook_times"] == 0 and info["va_kitchen_info"] == {"stock": {}}

    world.database.update("t_user", {"belly_num": 1000, "gold_num": 100}, [("uid", "=", uid)])
    cooked = await call(s, "kitchen.cook", 1, False)
    assert cooked["cook_times"] == 1 and 5 <= cooked["va_kitchen_info"]["stock"][1]["num"] <= 7
    assert _field(world, uid, "belly_num") == 1000 - 50
    with pytest.raises(RpcError):
        await call(s, "kitchen.cook", 2, False)  # cook level 1

    # Gold cooking: 2 then 4 gold (VIP 0 allows 20 a day).
    result = await call(s, "kitchen.goldCookByTimes", 1, False, 2)
    assert result["gold"] == 6 and _field(world, uid, "gold_num") == 94
    num = result["info"]["va_kitchen_info"]["stock"][1]["num"]
    assert 15 <= num <= 21

    # Selling: (600 + 60 × kitchen level 1) per portion, without a harbour or trade room.
    belly = _field(world, uid, "belly_num")
    expected = kitchen.sell_belly(world, uid, [{"id": 1, "num": num}])
    assert await call(s, "kitchen.sell", 1) == expected
    assert _field(world, uid, "belly_num") == belly + expected
    assert (await call(s, "kitchen.getUserKitchenInfo"))["va_kitchen_info"]["stock"][1]["num"] == 0
    assert await call(s, "kitchen.getCDTime", "cook") == 0


async def test_kitchen_order(world: World) -> None:
    cook_s, guest = await _character(world, 7972, name="Cook"), await _character(world, 7973, name="Guest")
    cook_uid, guest_uid = cook_s.uid or 0, guest.uid or 0
    switch.open_switches(world, cook_uid, [sailboat.SWITCH_BOAT, kitchen.SWITCH_KITCHEN])
    switch.open_switches(world, guest_uid, [sailboat.SWITCH_BOAT, kitchen.SWITCH_KITCHEN, kitchen.SWITCH_ORDER_LIST])
    await call(cook_s, "sailboat.openNewCabin", sailboat.KITCHEN)
    await call(cook_s, "kitchen.getUserKitchenInfo")
    world.database.update("t_user", {"group_id": 1}, [("uid", "in", [cook_uid, guest_uid])])
    before = _field(world, cook_uid, "belly_num"), _field(world, guest_uid, "belly_num")
    order = await call(guest, "kitchen.placeOrder", cook_uid, 1)
    assert order["targetUserBeOrderTimes"] == 1 and order["ordertimes"] == 1
    assert order["userBelly"] == 2 * order["targetUserBelly"] > 0
    assert _field(world, cook_uid, "belly_num") == before[0] + order["targetUserBelly"]
    assert _field(world, guest_uid, "belly_num") == before[1] + order["userBelly"]
    with pytest.raises(RpcError):
        await call(guest, "kitchen.placeOrder", cook_uid, 1)  # 30 s order cooldown
    info = await call(guest, "kitchen.getUserOrderInfo", cook_uid)
    assert info["be_order_times"] == 1 and info["kitchen_Lv"] == 1


def test_order_resets() -> None:
    import datetime

    day = datetime.datetime(2026, 12, 7)
    at = lambda h, m=0: int((day + datetime.timedelta(hours=h, minutes=m)).timestamp())  # noqa: E731
    assert kitchen._order_resets(at(9), at(12)) == 0
    assert kitchen._order_resets(at(9), at(13)) == 1
    assert kitchen._order_resets(at(13), at(21)) == 1
    assert kitchen._order_resets(at(21), at(24 + 13)) == 1
    assert kitchen._order_resets(at(9), at(48 + 21)) == 6
