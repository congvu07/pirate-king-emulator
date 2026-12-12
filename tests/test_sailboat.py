"""The main ship (``modules/sailboat.py``)."""

from __future__ import annotations

from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import hero, item, sailboat, switch, user
from pirate_king_server.world import World


async def test_ship_cabins_and_building_queue(world: World) -> None:
    s = await _character(world, 7701, name="Shipwright")
    uid = s.uid
    assert uid is not None
    assert sailboat.cabin_level(world, uid, sailboat.CAPTAIN_ROOM) == 0  # no ship before switch 6

    switch.open_switches(world, uid, [sailboat.SWITCH_BOAT])
    info = await call(s, "sailboat.getBoatInfo")
    ship = info["boat"]
    assert ship["boat_type"] == 1 and ship["va_boat_info"]["cabin_id_lv"] == {}
    assert [b["state"] for b in ship["va_boat_info"]["list_info"]] == ["F"]
    assert info["item"]["cannon_item_id"] == []
    captain = world.database.select_one("t_captain", ["sail_times"], [("uid", "=", uid)])
    assert captain is not None and captain["sail_times"] == world.table("CAPTAIN_ROOM")["sail_times_max"]

    assert await call(s, "sailboat.openNewCabin", sailboat.CAPTAIN_ROOM) == "ok"
    assert await call(s, "sailboat.openNewCabin", sailboat.SAILOR_01) == "ok"
    assert sailboat.is_cabin_open(world, uid, sailboat.SAILOR_01)
    assert not sailboat.is_cabin_open(world, uid, sailboat.MEDICAL_ROOM)  # its switch (10) is closed

    # A cabin stays below the main character's level.
    assert await call(s, "sailboat.upgradeCabinLv", sailboat.CAPTAIN_ROOM) == "err"
    master = hero.master_row(world, uid)
    world.database.update("t_hero", {"level": 10}, [("hid", "=", master["hid"])])
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    cost = world.table("CABIN_LV")[sailboat.CAPTAIN_ROOM][2]
    queue = await call(s, "sailboat.upgradeCabinLv", sailboat.CAPTAIN_ROOM)
    assert isinstance(queue, list) and queue[0]["state"] == "F"
    assert sailboat.cabin_level(world, uid, sailboat.CAPTAIN_ROOM) == 2
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) == belly - int(cost["belly"])

    # Gold clears the wait: one per started 10 minutes.
    gold = await call(s, "sailboat.clearCDByGold", 0)
    assert gold == -(-int(cost["time"]) // 600) or gold == 0
    assert await call(s, "sailboat.clearCDByGold", 0) == 0


async def test_ship_equipment(world: World) -> None:
    s = await _character(world, 7702, name="Franky")
    uid = s.uid
    assert uid is not None
    switch.open_switches(world, uid, [sailboat.SWITCH_BOAT])
    cannon = next(tid for tid in world.table("ITEMS")
                  if item.item_type(world, int(tid)) == item.BOATARM
                  and int(item.attr(world, int(tid), "arm_type") or 0) == 101)
    (item_id,) = item.add(world, int(cannon), 1)
    from pirate_king_server.modules import bag

    the_bag = bag.Bag(world, uid)
    assert the_bag.add_item(item_id)
    the_bag.update()
    assert (await call(s, "sailboat.equipItem", item_id, sailboat.WALLPIECE_SLOT))["add_success"] is False
    fitted = await call(s, "sailboat.equipItem", item_id, sailboat.CANNON_SLOT)
    assert fitted["add_success"] is True
    info = await call(s, "sailboat.getBoatInfo")
    assert info["boat"]["cannon_item_id"] == item_id and info["item"]["cannon_item_id"]["item_id"] == item_id
    removed = await call(s, "sailboat.removeItem", sailboat.CANNON_SLOT)
    assert removed["remove_success"] is True and bag.Bag(world, uid).grid_id(item_id)


def test_building_wait_capped_at_a_day() -> None:
    """🧪 A queue takes upgrades until it is 24 hours ahead (rpcfw: 4) and never waits longer (docs/progress.md)."""
    now = 1_000_000
    queue = {"va_boat_info": {"list_info": [{"state": sailboat.BUILDING_FREE, "endtime": now}]}}
    for _ in range(3):  # three 5-hour upgrades stack on one queue
        sailboat._add_build_time(queue, 18_000, now)
    assert queue["va_boat_info"]["list_info"][0] == {"state": sailboat.BUILDING_FREE, "endtime": now + 54_000}
    row = {"va_boat_info": {"list_info": [{"state": sailboat.BUILDING_FREE, "endtime": now + 80_000}]}}
    sailboat._add_build_time(row, 50_000, now)
    assert row["va_boat_info"]["list_info"][0] == {"state": sailboat.BUILDING_BUSY, "endtime": now + 86_400}
    row["va_boat_info"]["list_info"][0]["endtime"] = float(now + 500_000)
    sailboat._adjust_builders(row, now)
    assert row["va_boat_info"]["list_info"][0]["endtime"] == now + 86_400
