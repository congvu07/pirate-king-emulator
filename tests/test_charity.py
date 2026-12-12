"""Welfare: the daily salaries and the recharge chests."""

from __future__ import annotations

from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import achievements, charity, user
from pirate_king_server.world import World


async def test_salaries(world: World) -> None:
    s = await _character(world, 8501, name="Brook")
    uid = s.uid or 0
    fields = user.get_fields(world, uid, ["belly_num", "prestige_num"])
    belly, prestige = int(fields["belly_num"]), int(fields["prestige_num"])
    world.database.update(user.TABLE, {"vip": 1}, [("uid", "=", uid)])
    got = await call(s, "charity.onClicktoFetchSalary")
    assert got["PresigeSalary"] == "ok" and got["bountySalary"] == "ok" and got["VipSalary"] is not None
    level = user.master_level(world, uid)
    # The prestige salary's belly earns belly achievements first; their points set the bounty tier.
    bounty = achievements.salary_belly(world, uid)
    # the prestige tier; the bounty tier; VIP 1: prize 201, 1200 belly per level
    by_prestige = charity._tier(world.table("PRESTIGE_SALARY"), prestige)
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) == belly + by_prestige + bounty + 1200 * level
    again = await call(s, "charity.onClicktoFetchSalary")
    assert again == {"PresigeSalary": "err", "bountySalary": "err", "VipSalary": "err"}


async def test_recharge_chests(world: World) -> None:
    s = await _character(world, 8502, name="Jinbe")
    uid = s.uid or 0
    assert await call(s, "charity.fetchCharity", 0) == "err"  # nothing charged
    world.database.insert("t_bbpay_gold", {"uid": uid, "gold_num": 150000})
    got = await call(s, "charity.fetchCharity", 0)
    assert got["prized_id"] == 1 and got["bag"]
    assert await call(s, "charity.fetchCharity", 0) == "err"  # once
    assert await call(s, "charity.fetchCharity", 1) == "err"  # 200,000 needed
    assert (await call(s, "charity.getCharityInfo"))["prize_id"] == 1


async def test_chests_with_unknown_wearables(world: World) -> None:
    """Chests 5-8 hold items the server has no template for (1110001-1110003): paid without them."""
    s = await _character(world, 8503, name="Franky")
    uid = s.uid or 0
    world.database.insert("t_bbpay_gold", {"uid": uid, "gold_num": 999999})
    assert 1110001 not in world.table("ITEMS")
    got = await call(s, "charity.fetchCharity", 4)
    assert got != "err" and got["prized_id"] == 16 and got["bag"]
    assert all(entry["item_id"] in world.table("ITEMS") for entry in charity._prize(world, 105)["item"])


async def test_random_gift_bag_opens(world: World) -> None:
    """Item 60017 (a random 5-star gem bag, type RANDGIFT): used like a gift (rpcfw's RandGiftItem is a GiftItem),
    giving its drop."""
    from pirate_king_server.modules import bag

    s = await _character(world, 8504, name="Usopp")
    uid = s.uid or 0
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(60017, 1)
    the_bag.update()
    gid, iid = next((g, i) for g, i in the_bag.bags[bag.USER].items()
                    if (r := bag.item.get(world, i)) is not None and int(r["item_template_id"]) == 60017)
    world.database.update(bag.item.TABLE, {"item_time": 0}, [("item_id", "=", iid)])  # use_req_delaytime 1 s
    got = await call(s, "bag.useItem", gid, iid, 1)
    assert got["use_success"] is True
    templates = {int(r["item_template_id"]) for i in bag.Bag(world, uid).bags[bag.USER].values()
                 if (r := bag.item.get(world, i)) is not None}
    assert 60017 not in templates and templates


async def test_bags_without_a_drop_table(world: World) -> None:
    """The 148 random gift bags whose drop table exists nowhere get invented contents (content/bag_drops.py):
    60047, a 5-6 star devil fruit bag, gives a devil fruit of quality 5-6."""
    from pirate_king_server.content import bag_drops
    from pirate_king_server.modules import bag

    drops = world.table("DROPITEM")
    missing = [k for k, v in world.table("ITEMS").items()
               if "use_drop_template_id" in (v.get("use_info") or {})
               and int(v["use_info"]["use_drop_template_id"]) not in drops]
    assert len(missing) == 148 and all(bag_drops.table(world, k) for k in missing)

    s = await _character(world, 8505, name="Nami")
    uid = s.uid or 0
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(60047, 1)
    the_bag.update()
    gid, iid = next((g, i) for g, i in the_bag.bags[bag.USER].items()
                    if (r := bag.item.get(world, i)) is not None and int(r["item_template_id"]) == 60047)
    world.database.update(bag.item.TABLE, {"item_time": 0}, [("item_id", "=", iid)])
    assert (await call(s, "bag.useItem", gid, iid, 1))["use_success"] is True
    got = [int(r["item_template_id"]) for i in bag.Bag(world, uid).bags[bag.USER].values()
           if (r := bag.item.get(world, i)) is not None and int(r["item_template_id"]) != 60047]
    fruits = [t for t in got if int(world.table("ITEMS")[t].get("type") or 0) == 6]
    assert fruits and all(5 <= int(world.table("ITEMS")[t]["item_quality"]) <= 6 for t in fruits)
