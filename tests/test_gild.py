"""Gilding and devil fruit evolution (``modules/forge.py``)."""

from __future__ import annotations

from test_exchange import _give
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import apple_factory, bag, forge, item, switch, user
from pirate_king_server.world import World

ARM, FRUIT = 11601, 82721  # gilding_id 1


async def test_gild_and_ungild(world: World) -> None:
    s = await _character(world, 9951)
    uid = s.uid or 0
    arm = _give(world, uid, ARM)
    assert await call(s, "forge.gild", arm) == []  # switch closed
    switch.open_switches(world, uid, [forge.SWITCH_CRYSTAL])
    assert await call(s, "forge.gild", arm) == {"gild_success": False}  # no stones
    costs = world.table("EQUIP_GILD_COST")[1]
    the_bag = bag.Bag(world, uid)
    the_bag.add_by_template(forge.GILD_STONE, int(costs[1][0]) + int(costs[2][0]))
    the_bag.update()
    world.database.update(user.TABLE, {"belly_num": 10**7}, [("uid", "=", uid)])
    for _ in range(2):
        assert (await call(s, "forge.gild", arm))["gild_success"]
    row = item.get(world, arm)
    assert row is not None and row["va_item_text"]["gildlevel"] == 2
    assert bag.Bag(world, uid).item_num_by_template(forge.GILD_STONE) == 0
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    assert (await call(s, "forge.unGild", arm))["ungild_success"]
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - int(costs[0])
    assert bag.Bag(world, uid).item_num_by_template(forge.GILD_STONE) == int(costs[1][0]) + int(costs[2][0])


async def test_fruit_evolution(world: World) -> None:
    s = await _character(world, 9952)
    uid = s.uid or 0
    fruit = _give(world, uid, FRUIT)
    cost = int(item.attr(world, FRUIT, "fine_cost")[0])
    assert not (await call(s, "forge.demonEvoUp", fruit))["gild_success"]
    apple_factory.update(world, uid, kernel=cost)
    assert await call(s, "forge.demonEvoPanel") == cost
    assert await call(s, "forge.demonEvoUp", fruit) == {"gild_success": True, "demon_kernel": 0}
    row = item.get(world, fruit)
    assert row is not None and row["va_item_text"]["evo_level"] == 1
