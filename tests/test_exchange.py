"""Item exchanges (``modules/exchange.py``)."""

from __future__ import annotations

from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, exchange, horsedecoration, item, jewelry, soul, user
from pirate_king_server.world import World

ARM, ARM_UPGRADE, JEWELRY, MOUNT, APPLE = 11201, 11501, 177018, 2400001, 82721


def _give(world: World, uid: int, template_id: int, text: dict | None = None) -> int:
    item_id = item.add(world, template_id)[0]
    if text is not None:
        row = item.get(world, item_id)
        assert row is not None
        item.set_text(world, item_id, {**dict(row["va_item_text"] or {}), **text})
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_item(item_id)
    the_bag.update()
    return item_id


def _rich(world: World, uid: int) -> None:
    world.database.update(user.TABLE, {"experience_num": 10**7, "belly_num": 10**8}, [("uid", "=", uid)])


def test_value_list() -> None:
    for _ in range(50):
        values = exchange.value_list({0: 3500, 1: 500, 2: 2000})
        assert len(values) == 5 and sum(values) <= exchange.MODULUS and min(values) >= 0


async def test_break_and_receive(world: World) -> None:
    s = await _character(world, 9941)
    uid = s.uid or 0
    _rich(world, uid)
    arm = _give(world, uid, ARM)
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    got = await call(s, "exchange.exchangeItem", arm)
    assert got["exchange_success"] and got["va_items"]
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) > belly
    info = await call(s, "exchange.getExchangeInfo")
    assert info["va_items"] == got["va_items"] and info["exchange_item"]["item_id"] == arm
    assert not (await call(s, "exchange.exchangeItem", _give(world, uid, ARM)))["exchange_success"]  # one at a time
    modified = await call(s, "exchange.recieveItem")
    assert modified
    the_bag = bag.Bag(world, uid)
    assert all(the_bag.item_num_by_template(t) >= n for t, n in got["va_items"].items())
    assert await call(s, "exchange.recieveItem") == []
    assert exchange.load(world, uid) == {"item_id": 0, "va_items": {}}


async def test_direct(world: World) -> None:
    s = await _character(world, 9942)
    uid = s.uid or 0
    data = world.table("DIRECTEXCHANGE")[1]
    the_bag = bag.Bag(world, uid)
    the_bag.add_by_template(int(data["exchange_item_id"]), int(data["item_num"]) * 2)
    the_bag.update()
    assert (await call(s, "exchange.exchangeDirectItem", 1, 2))["exchange_success"]
    the_bag = bag.Bag(world, uid)
    assert the_bag.item_num_by_template(int(data["target_item_id"])) == 2 * int(data["target_item_num"])
    assert not (await call(s, "exchange.exchangeDirectItem", 1, 1))["exchange_success"]


async def test_gems(world: World) -> None:
    s = await _character(world, 9943)
    uid = s.uid or 0
    target, data = next((k, v) for k, v in world.table("GEMEXCHANGE").items() if int(v["req_item_num"]) == 3)
    gem_tpl = next(t for t, v in world.table("ITEMS").items() if int(v["type"]) == item.GEM and t != 99999)
    gems = [_give(world, uid, gem_tpl, {"exp": 10}) for _ in range(3)]
    assert not (await call(s, "exchange.exchangeGemItem", gems[:2], target))["exchange_success"]
    assert item.get(world, gems[0]) is not None  # rolled back
    got = await call(s, "exchange.exchangeGemItem", gems, target)
    assert got["exchange_success"] and all(item.get(world, g) is None for g in gems)
    new = next(r for r in (item.get(world, i) for i in bag.Bag(world, uid).bags[bag.USER].values()) if r
               and int(r["item_template_id"]) == target)
    assert new["va_item_text"]["exp"] == 30


async def test_upgrade(world: World) -> None:
    s = await _character(world, 9944)
    uid = s.uid or 0
    _rich(world, uid)
    data = world.table("ARMEXCHANGE")[ARM_UPGRADE]
    old = _give(world, uid, ARM_UPGRADE, {"reinforce_level": 5})
    souls = soul.load(world, uid)
    souls["purple"] = 100
    soul.save(world, souls)
    assert not (await call(s, "exchange.exchangeArmItem", ARM_UPGRADE, old))["exchange_success"]  # no items
    the_bag = bag.Bag(world, uid)
    the_bag.add_many_by_template(data["exchange_req_items"])
    the_bag.update()
    got = await call(s, "exchange.exchangeArmItem", ARM_UPGRADE, old)
    assert got["exchange_success"]
    new = item.get(world, got["target_item_id"])
    assert new is not None and int(new["item_template_id"]) == int(data["target_item_id"])
    assert 0 < new["va_item_text"]["reinforce_level"] <= 5 and item.get(world, old) is None
    assert soul.load(world, uid)["purple"] == 50


async def test_jewelry_mount_and_fruit(world: World) -> None:
    s = await _character(world, 9945)
    uid = s.uid or 0
    _rich(world, uid)
    piece = _give(world, uid, JEWELRY, {"reinforce_level": 3})
    before = jewelry.load(world, uid)
    got = await call(s, "exchange.exchangeJewelryItem", piece)
    assert got["items"]["elementsStone"] == 160 + 2 + 6 + 13
    assert jewelry.load(world, uid)["element"] == before["element"] + got["items"]["elementsStone"]

    crystals = horsedecoration.load(world, uid)["resource"]
    assert (await call(s, "exchange.exchangeHorseDecorationItem", _give(world, uid, MOUNT)))["exchange_success"]
    assert horsedecoration.load(world, uid)["resource"] == crystals + 8000

    got = await call(s, "exchange.exchangeDaimonAppleItem", _give(world, uid, APPLE))
    assert got["exchange_success"] and got["va_items"] == {120047: 4050}
    assert not (await call(s, "exchange.exchangeDaimonAppleItem", _give(world, uid, APPLE)))["exchange_success"]


async def test_jewelry_transfer_and_rebirth(world: World) -> None:
    s = await _character(world, 9946)
    uid = s.uid or 0
    _rich(world, uid)
    a = _give(world, uid, JEWELRY, {"reinforce_level": 2, "seal": {1: 101}})
    b = _give(world, uid, JEWELRY)
    assert not (await call(s, "jewelry.sealTransfer", a, b, 1))["success"]  # no energy stones yet
    jewelry.add_stones(world, uid, energy=20)
    got = await call(s, "jewelry.sealTransfer", a, b, 1)
    assert got["success"] and got["seal_info_b"] == {1: 101} and got["energy"] == 20 and got["gold"] == 150
    assert jewelry.load(world, uid)["energy"] == 0

    element = jewelry.load(world, uid)["element"]
    got = await call(s, "jewelry.reBrith", a)
    assert got["success"] and got["elementsStone"] == 0 + 2 + 6
    assert jewelry.load(world, uid)["element"] == element + 8
    row = item.get(world, a)
    assert row is not None and row["va_item_text"]["reinforce_level"] == 0
