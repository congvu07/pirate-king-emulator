"""Jewelry enhancing and seal refreshing (``modules/jewelry.py``)."""

from __future__ import annotations

from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, hero, item, jewelry, switch, user
from pirate_king_server.world import World

TEMPLATE = 177018  # enhancing always succeeds; 2 seal layers, opening at levels 0 and 4


async def test_jewelry(world: World) -> None:
    s = await _character(world, 8004, name="Robin")
    uid = s.uid or 0
    switch.open_switches(world, uid, [jewelry.SWITCH_JEWELRY_REINFORCE])
    master = hero.master_row(world, uid)
    master["level"] = 10  # at most 10 / 5 × 2 = 4 levels
    hero.save(world, master)
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(TEMPLATE, 1)
    the_bag.update()
    item_id = the_bag.item_ids_by_type(item.JEWELRY)[0]

    assert await call(s, "jewelry.getStrengthInfo") == 0
    assert (await call(s, "jewelry.reinforce", item_id, 3))["ret"] == "err"  # no stones
    jewelry.add_stones(world, uid, energy=100, element=50)
    done = await call(s, "jewelry.reinforce", item_id, 10)  # 2 + 6 + 13 + 22 = 43 stones for 4 levels
    assert done["ret"] == "ok" and done["rein_lvl"] == 4 and done["elecost"] == 43
    assert await call(s, "jewelry.getStrengthInfo") == 7

    world.database.update("t_user", {"belly_num": 100000, "gold_num": 100}, [("uid", "=", uid)])
    row = item.get(world, item_id)
    assert row is not None
    seal_before = jewelry._text(row)[jewelry.SEAL]
    layers = [1, 2] if 1 in seal_before else [1]
    fresh = await call(s, "jewelry.refresh", item_id, jewelry.REFRESH_ENERGY, layers)
    assert fresh["costenergy"] == 20 * len(layers) + (20 if len(layers) == 2 else 0)
    assert set(fresh["fresh"]) == set(layers)
    kept = await call(s, "jewelry.replace", item_id, 0)
    assert kept["success"] and kept["freshinfo"] == {} and all(kept["sealinfo"][x] for x in layers)
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) < 100000
    info = await call(s, "jewelry.refreshInfo")
    assert info["energy"] == 100 - fresh["costenergy"] and "vip_time" not in info


async def test_apple_factory(world: World) -> None:
    from pirate_king_server.modules import apple_factory

    s = await _character(world, 8005, name="Franky")
    uid = s.uid or 0
    assert await call(s, "applefactory.getInfo") == {"apple_experience": 0}
    assert await call(s, "applefactory.compose", 60140) is False  # no materials
    apple_factory.update(world, uid, kernel=12)
    assert (await call(s, "jewelry.refreshInfo"))["emoyinzi"] == 12
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(120047, 60750) and the_bag.add_by_template(120048, 3)
    the_bag.update()
    world.database.update("t_user", {"gold_num": 150}, [("uid", "=", uid)])
    made = await call(s, "applefactory.compose", 60140)
    assert made["curgold"] == 50
    assert made["baginfo"]  # materials used up, the fruit added
