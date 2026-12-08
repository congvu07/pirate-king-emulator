"""Hero goodwill (``modules/goodwill.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, hero, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def _gold(world: World, uid: int) -> int:
    return int(user.get_fields(world, uid, ["gold_num"])["gold_num"])


async def test_goodwill(world: World) -> None:
    s = await _character(world, 8008, name="Vivi")
    uid = s.uid or 0
    world.database.update("t_user", {"vip": 0, "gold_num": 100}, [("uid", "=", uid)])  # VIP 0: one free a day
    hero.add_new_hero_to_pub(world, uid, 10022)
    await call(s, "hero.recruit", 10022)
    crew = next(r for r in hero.recruited(world, uid).values() if int(r["htid"]) == 10022)
    hid = int(crew["hid"])

    assert await call(s, "hero.addGoodwillByGold", hid) == {"ret": "ok"}  # free
    assert _gold(world, uid) == 100
    await call(s, "hero.addGoodwillByGold", hid)  # 10 gold
    assert _gold(world, uid) == 90
    gw = hero.get_row(world, hid)["va_hero"]["goodwill"]  # type: ignore[index]
    assert gw["exp"] == 2000 and gw["level"] == 0

    # 151101 is type 1 (neither liked nor disliked by 10022), 100 goodwill each; a 1-gold box adds 15 %.
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(151101, 5)
    the_bag.update()
    item_id = the_bag.item_ids_by_type(14)[0]
    gid = the_bag.grid_id(item_id)
    with pytest.raises(RpcError):
        await call(s, "hero.addGoodwillByItem", hid, gid, item_id, 2, 4)  # 2 gold per item: no such box
    await call(s, "hero.addGoodwillByItem", hid, gid, item_id, 2, 2)
    assert hero.get_row(world, hid)["va_hero"]["goodwill"]["exp"] == 2000 + 229  # 2 × 100 × 1.15 floors to 229 in floating point, as in PHP; type: ignore[index]
    assert _gold(world, uid) == 88

    master = hero.master_row(world, uid)
    with pytest.raises(RpcError):
        await call(s, "hero.heritageGoodwill", hid, master["hid"], 0)  # not to the main character


async def test_rebirth(world: World) -> None:
    s = await _character(world, 8018, name="Mr3")
    uid = s.uid or 0
    hero.add_new_hero_to_pub(world, uid, 10022)
    await call(s, "hero.recruit", 10022)
    master = hero.master_row(world, uid)
    master["level"] = 60
    hero.save(world, master)
    crew = next(r for r in hero.recruited(world, uid).values() if int(r["htid"]) == 10022)
    crew["level"] = 49
    hero.save(world, crew)
    with pytest.raises(RpcError):
        await call(s, "hero.rebirth", 10022)  # level 50 needed
    crew["level"], crew["exp"] = 52, 0
    hero.save(world, crew)
    assert (await call(s, "hero.rebirth", 10022))["ret"] == "ok"
    reborn = hero.get_row(world, int(crew["hid"]))
    assert reborn is not None and int(reborn["rebirthNum"]) == 1
    assert 1 < int(reborn["level"]) < 52  # levels 51 and 52's experience is kept
    assert 0 in {int(k) for k in reborn["va_hero"]["daimonApple"]}  # 10022's first fruit slot opens at rebirth 1
