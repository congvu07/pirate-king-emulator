"""Devil fruits on heroes and at the forge (``modules/daimon_apple.py``)."""

from __future__ import annotations

from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import apple_factory, bag, daimon_apple, hero, item, user
from pirate_king_server.world import World

PURPLE_FRUIT, GREEN_FRUIT = 82721, 81001  # quality 6 (removable for 10 gold) / quality 4


def _add(world: World, uid: int, template_id: int) -> int:
    (item_id,) = item.add(world, template_id)
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_item(item_id)
    the_bag.update()
    return int(item_id)


async def test_devil_fruits(world: World) -> None:
    s = await _character(world, 8006, name="Brook")
    uid = s.uid or 0
    master = hero.master_row(world, uid)
    hid = int(master["hid"])
    slots = {int(k): int(v) for k, v in master["va_hero"]["daimonApple"].items()}
    pos = next(p for p, v in slots.items() if v == 0)

    fruit = _add(world, uid, PURPLE_FRUIT)
    assert await call(s, "hero.addDaimonApple", hid, fruit, pos) is True
    assert not bag.Bag(world, uid).grid_id(fruit)
    assert await call(s, "hero.addDaimonApple", hid, _add(world, uid, PURPLE_FRUIT), pos) is False  # taken
    world.database.update("t_user", {"gold_num": 15}, [("uid", "=", uid)])
    assert (await call(s, "hero.removeDaimonApple", hid, pos, 4))["remove_success"] is False
    removed = await call(s, "hero.removeDaimonApple", hid, pos, daimon_apple.REMOVE_BY_GOLD)
    assert removed["remove_success"] and bag.Bag(world, uid).grid_id(fruit)
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == 5
    assert await call(s, "hero.openDaimonAppleByItem", hid, 5) is None  # no slot data in CREATURES

    # Fusing: a level-0 green fruit with 1000 gathered experience feeds the purple one.
    green = _add(world, uid, GREEN_FRUIT)
    item.set_text(world, green, {"exp": 1000})
    fused = await call(s, "forge.daimonAppleFuseAll", fruit)
    assert fused["fuse_success"] and fused["fuse_item"] == 1000 and not bag.Bag(world, uid).grid_id(green)

    # Overflow goes to the factory; levelling by experience pours it back.
    row = item.get(world, fruit)
    assert row is not None
    top = daimon_apple.max_level_exp(world, row)
    green = _add(world, uid, GREEN_FRUIT)
    item.set_text(world, green, {"exp": top})
    assert (await call(s, "forge.daimonAppleFuse", fruit, green))["fuse_success"] == "ok"
    assert apple_factory.load(world, uid)["apple_experience"] == 1000
    assert await call(s, "forge.daimonAppleLevelUpByExp", fruit) is False  # already at the top


async def test_fruit_composite_split_transfer(world: World) -> None:
    from pirate_king_server.modules import soul

    s = await _character(world, 8007, name="Jinbe")
    uid = s.uid or 0
    assert await call(s, "daimonApple.getInfo") == []
    first, second = _add(world, uid, 82704), _add(world, uid, 82705)
    item.set_text(world, first, {"exp": 500})
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(daimon_apple.COMPOSITE_ITEM, 12)
    the_bag.update()
    world.database.update("t_user", {"belly_num": 100000, "gold_num": 150}, [("uid", "=", uid)])
    assert await call(s, "daimonApple.composite", first, second, 1) is False  # no purple souls
    souls = soul.load(world, uid)
    souls["purple"] = 600
    soul.save(world, souls)

    # Experience moves to the other fruit for 50 gold first.
    moved = await call(s, "daimonApple.transfer", first, second)
    assert moved["transfer_success"] == "ok" and moved["newiteminfo"]["va_item_text"]["exp"] == 500

    made = await call(s, "daimonApple.composite", first, second, 1)
    fused = int(made["item"]["item_id"])
    assert int(made["item"]["item_template_id"]) == 83085 and soul.load(world, uid)["purple"] == 0
    assert item.get(world, first) is None and item.get(world, second) is None

    item.set_text(world, fused, {"exp": 40})
    assert await call(s, "daimonApple.split", fused)
    assert bag.Bag(world, uid).item_num_by_template(82704) == 1
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == 0
    assert apple_factory.load(world, uid)["apple_experience"] == 40 + int(item.attr(world, 83085, "exp") or 0)
