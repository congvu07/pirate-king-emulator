"""The six point shops of ``exchangeshop.exItem`` (client price lists, GM-given points)."""

from __future__ import annotations

from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, exchange_shop
from pirate_king_server.world import World


def _give(world: World, uid: int, **points: int) -> None:
    exchange_shop.load(world, uid)
    world.database.update(exchange_shop.TABLE, points, [("uid", "=", uid)])


async def test_point_shops(world: World) -> None:
    s = await _character(world, 8016, name="Pell")
    uid = s.uid or 0
    lists = exchange_shop.price_lists(world)
    assert {k: len(v) for k, v in lists.items()} == {"starshop": 7, "cardshop": 42, "worldtree": 20,
                                                     "worldboatshop": 10, "bullfightarenashop": 16,
                                                     "scratchcardshop": 15}
    star = lists["starshop"][1]  # 3000 stars, one at a time
    assert await call(s, "exchangeshop.exItem", "starshop", 1, 1) == "point"
    _give(world, uid, starpoint=star.price + 5)
    grids = await call(s, "exchangeshop.exItem", "starshop", 1, 1)
    assert isinstance(grids, dict) and bag.Bag(world, uid).item_num_by_template(star.template) == star.count
    info = await call(s, "exchangeshop.exchangShopInfo", "starshop")
    assert info["starpoint"] == 5 and info["exiteminfo"] == {"1": 1}

    tree = next(g for g in lists["worldtree"].values() if g.kind == 1 and not g.level)  # paid with hero points
    _give(world, uid, heroPoint=tree.hero_price * 2, contribute=0)
    assert await call(s, "exchangeshop.exItem", "worldtree", tree.id, 2) != "point"
    assert exchange_shop.load(world, uid)["heroPoint"] == 0

    card = lists["cardshop"][1]  # needs level 100
    _give(world, uid, bindPoint=card.price, unbindPoint=card.price)
    assert await call(s, "exchangeshop.exItem", "cardshop", 1, 1) == "level"
    cheap = next(g for g in lists["cardshop"].values() if g.level <= 1 and g.price)
    _give(world, uid, bindPoint=cheap.price // 2, unbindPoint=cheap.price)
    assert isinstance(await call(s, "exchangeshop.exItem", "cardshop", cheap.id, 1), dict)
    row = exchange_shop.load(world, uid)
    assert row["bindPoint"] == 0 and row["unbindPoint"] == cheap.price - (cheap.price - cheap.price // 2)

    second = lists["worldboatshop"][2]  # needs item 1 bought first
    _give(world, uid, resource=10 ** 7)
    world.database.update("t_user", {"prestige_num": 10 ** 7}, [("uid", "=", uid)])
    assert await call(s, "exchangeshop.exItem", "worldboatshop", 2, 1) in ("pre", "level")
    assert second.pre_id == 1
    scratch = next(g for g in lists["scratchcardshop"].values() if not g.level and g.batch)
    before = exchange_shop.load(world, uid)["resource"]
    await call(s, "exchangeshop.exItem", "scratchcardshop", scratch.id, 3)
    assert exchange_shop.load(world, uid)["resource"] == before - 3 * scratch.price
    limited = next(g for g in lists["cardshop"].values() if g.limit and not g.level and g.id != cheap.id)
    _give(world, uid, unbindPoint=limited.price * 2)
    assert isinstance(await call(s, "exchangeshop.exItem", "cardshop", limited.id, 1), dict)
    if limited.limit == 1:
        assert await call(s, "exchangeshop.exItem", "cardshop", limited.id, 1) == "limit"
