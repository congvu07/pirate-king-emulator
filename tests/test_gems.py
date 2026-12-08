"""Gems at the forge (``modules/gems.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, gems, item, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World

GEM_WEAPON, GEM_ARMOUR, SABER = 177020, 177022, 11001  # gems for arm types 1 and 2; the saber is type 1, hole 1


def _bag_items(world: World, uid: int, template_id: int) -> list[int]:
    ids = bag.Bag(world, uid).bags[bag.USER].values()
    return [i for i in ids if i and int(item.get(world, i)["item_template_id"]) == template_id]  # type: ignore[index]


async def test_gems(world: World) -> None:
    s = await _character(world, 7995, name="Franky")
    uid = s.uid or 0
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(GEM_WEAPON, 2) and the_bag.add_by_template(GEM_ARMOUR, 1)
    assert the_bag.add_by_template(SABER, 1)
    the_bag.update()
    (first, second), (armour_gem,), (saber,) = (_bag_items(world, uid, t) for t in (GEM_WEAPON, GEM_ARMOUR, SABER))
    assert await call(s, "forge.fuse", first, second) is False  # switch closed
    switch.open_switches(world, uid, [gems.SWITCH_GEM_FUSE])

    # Fusing: 500 template experience; level 2 needs 904.
    assert await call(s, "forge.fuse", first, second) is True
    row = item.get(world, first)
    assert row is not None and row["va_item_text"]["exp"] == 500 and item.gem_level(world, row) == 1
    assert _bag_items(world, uid, GEM_WEAPON) == [first]
    assert gems.next_level_exp(world, row) == 404

    # Gem experience fills up to the next level.
    world.database.update("t_user", {"gem_exp": 1000}, [("uid", "=", uid)])
    assert await call(s, "forge.gemLevelUpByExp", first) == {"levelup_success": True, "cost_exp": 404}
    row = item.get(world, first)
    assert row is not None and item.gem_level(world, row) == 2
    assert user.get_fields(world, uid, ["gem_exp"])["gem_exp"] == 596

    # Inlaying: the armour gem does not fit a sword; the weapon gem does.
    assert await call(s, "forge.enchase", saber, armour_gem, 1) is False
    assert await call(s, "forge.enchase", saber, first, 2) is False  # no hole 2
    assert await call(s, "forge.enchase", saber, first, 1) is True
    holes = item.get(world, saber)["va_item_text"]["arm_enchanse"]  # type: ignore[index]
    assert {int(k): v for k, v in holes.items()} == {1: first}
    assert _bag_items(world, uid, GEM_WEAPON) == []
    assert await call(s, "forge.enchase", saber, armour_gem, 1) is False  # occupied

    assert await call(s, "forge.split", saber, 1)
    assert _bag_items(world, uid, GEM_WEAPON) == [first]
    assert await call(s, "forge.split", saber, 1) == []


async def test_compose(world: World) -> None:
    s = await _character(world, 7996, name="Brook")
    uid = s.uid or 0
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(40001, 2)
    the_bag.update()
    world.database.update("t_user", {"belly_num": 10000}, [("uid", "=", uid)])
    result = await call(s, "forge.compose", 1)  # 2 × 40001 + 10000 belly → 40004, 50 %
    assert user.get_fields(world, uid, ["belly_num"])["belly_num"] == 0
    assert _bag_items(world, uid, 40001) == []
    assert bool(_bag_items(world, uid, 40004)) == result["compose_success"]
    assert await call(s, "forge.compose", 1) == []  # nothing left to pay with


async def test_element_stones(world: World) -> None:
    from pirate_king_server.modules import hero

    s = await _character(world, 8011, name="Pell")
    uid = s.uid or 0
    the_bag = bag.Bag(world, uid)
    target, eaten, other = (item.add(world, t)[0] for t in (91000, 91011, 91011))
    assert the_bag.add_items([target, eaten, other])
    the_bag.update()
    assert await call(s, "forge.elementFuse", target, eaten) is True
    gained = int(item.attr(world, 91011, "exp"))
    assert item.get(world, target)["va_item_text"]["exp"] == gained  # type: ignore[index]
    done = await call(s, "forge.elementFuseAll", target)
    assert done["fuse_success"] and done["fuse_item"] == 2 * gained and item.get(world, other) is None

    # Wearing: position 1 takes element type 1 (91000), which needs level 105 / 12 rebirths.
    master = hero.master_row(world, uid)
    with pytest.raises(RpcError):
        await call(s, "hero.addElementItem", master["hid"], 1, target)  # not unlocked
    switch.open_switches(world, uid, [hero.SWITCH_ELEMENT])
    assert (await call(s, "hero.addElementItem", master["hid"], 2, target))["add_success"] is False  # wrong slot
    assert (await call(s, "hero.addElementItem", master["hid"], 1, target))["add_success"] is False  # too low
    master["level"] = 105
    hero.save(world, master)
    assert (await call(s, "hero.addElementItem", master["hid"], 1, target))["add_success"] is True
    assert await call(s, "hero.removeElementItem", master["hid"], 1)


async def test_move_all_arming_and_jewelry(world: World) -> None:
    from pirate_king_server.modules import hero

    s = await _character(world, 8012, name="Chopper")
    uid = s.uid or 0
    hero.add_new_hero_to_pub(world, uid, 10022)
    await call(s, "hero.recruit", 10022)
    crew = next(r for r in hero.recruited(world, uid).values() if int(r["htid"]) == 10022)
    master = hero.master_row(world, uid)
    before = dict(master["va_hero"]["arming"])
    assert await call(s, "hero.moveAllArmingAndJewelry", master["hid"], crew["hid"]) == "ok"
    moved = hero.get_row(world, int(crew["hid"]))
    assert moved is not None
    assert {int(k): int(v) for k, v in moved["va_hero"]["arming"].items()} == {int(k): int(v) for k, v in before.items()}


async def test_element_experience(world: World) -> None:
    from pirate_king_server.modules import elementsys

    s = await _character(world, 8013, name="Kohza")
    uid = s.uid or 0
    assert await call(s, "purchaseExp.getInfo") == {"exp": 0, "times": [0, 5, 20, 20, 20]}
    world.database.update("t_user", {"belly_num": 300000, "gold_num": 0}, [("uid", "=", uid)])
    bought = await call(s, "purchaseExp.buyElementExp", 1)
    assert bought == {"exp": 500, "times": [0, 4, 20, 20, 20]}
    with pytest.raises(RpcError):
        await call(s, "purchaseExp.buyElementExp", 2)  # 600 gold
    stone = item.add(world, 91000)[0]
    need = elementsys.next_level_exp(world, item.get(world, stone))  # type: ignore[arg-type]
    poured = await call(s, "forge.elementFuseExp", stone)
    assert poured == {"levelup_success": True, "cost_exp": min(need, 500)}
    assert (await call(s, "purchaseExp.getInfo"))["exp"] == 500 - min(need, 500)


async def test_element_game(world: World) -> None:
    from pirate_king_server.modules import elementsys

    board = elementsys._test_matrix()
    runs = elementsys._matches(board)
    assert ["0,0", "1,0", "2,0", "3,0"] in runs and ["0,0", "0,1", "0,2"] in runs
    assert elementsys.score([["a"] * 3, ["b"] * 4]) == 20 + 26 + 15  # two matches: a 15 combo bonus

    s = await _character(world, 8014, name="Igaram")
    uid = s.uid or 0
    with pytest.raises(RpcError):
        await call(s, "elementsys.getGameInfo")
    switch.open_switches(world, uid, [elementsys.SWITCH_ELEMENT])
    info = await call(s, "elementsys.getGameInfo")
    assert info["playtimes"] == 3 and info["movetimes"] == 15 and len(info["va_info"]["matrix"]) == 56
    world.database.update("t_user", {"gold_num": 200}, [("uid", "=", uid)])
    paid = await call(s, "elementsys.clear", 1)
    assert paid["element_score"] == 370 and paid["playtimes"] == 2 and paid["movetimes"] == 15
    black = next(k for k, v in paid["va_info"]["matrix"].items() if v == [7, 1])
    assert (await call(s, "elementsys.moveStone", "6,6", black))["movetimes"] == 14
    fresh = await call(s, "elementsys.refresh")
    assert fresh["refreshtimes"] == 4
    scored = await call(s, "elementsys.clear")
    assert scored["playtimes"] == 1 and scored["element_score"] >= 370


async def test_element_exchange(world: World) -> None:
    from pirate_king_server.modules import elementsys

    s = await _character(world, 8015, name="Chaka")
    uid = s.uid or 0
    info = await call(s, "exchangeshop.exchangShopInfo")
    assert info["exiteminfo"] == [] and info["resource"] == 0
    with pytest.raises(RpcError):
        await call(s, "exchangeshop.exItem", "elementshop", 1, 1)  # 2250 score needed
    with pytest.raises(RpcError):
        await call(s, "exchangeshop.exItem", "starshop", 1, 1)
    row = elementsys.game_info(world, uid)
    row["element_score"] = 5000
    elementsys._save_game(world, row)
    bought = await call(s, "exchangeshop.exItem", "elementshop", 1, 2)
    assert bought["resource"] == 500 and bag.Bag(world, uid).item_num_by_template(91000) == 2
    assert await call(s, "exchangeshop.getIsReward") == "err"
