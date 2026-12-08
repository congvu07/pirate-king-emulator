"""NPC shops (``modules/trade.py``) and gem exploring (``modules/explore.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, city, explore, item, switch, trade, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def _belly(world: World, uid: int) -> int:
    return int(user.get_fields(world, uid, ["belly_num"])["belly_num"])


def _set(world: World, uid: int, **fields: int) -> None:
    world.database.update("t_user", fields, [("uid", "=", uid)])


async def test_buy_sell_and_buy_back(world: World) -> None:
    s = await _character(world, 7941)
    uid = s.uid or 0
    entry = world.table("SHOP")[6]["items"][1]  # 11002 for 6000 belly
    _set(world, uid, belly_num=10000)
    grids = await call(s, "trade.buy", 6, 1, 1)
    assert grids and _belly(world, uid) == 4000
    assert await call(s, "trade.buy", 6, 1, 1) == []  # 6000 more needed
    assert _belly(world, uid) == 4000
    (gid, grid), = grids.items()
    item_id = int(grid["item_id"])
    assert int(grid["item_template_id"]) == int(entry["item_template_id"])
    price = int(item.attr(world, int(entry["item_template_id"]), "sell_price"))
    sold = await call(s, "trade.sell", gid, item_id, 1)
    assert sold["item_info"]["item_id"] == item_id and _belly(world, uid) == 4000 + price
    assert bag.Bag(world, uid).grid_id(item_id) == 0
    assert item_id in await call(s, "trade.repurchaseInfo")
    assert await call(s, "trade.repurchase", item_id)
    assert _belly(world, uid) == 4000 and bag.Bag(world, uid).grid_id(item_id) != 0
    assert await call(s, "trade.repurchaseInfo") == {}
    assert await call(s, "trade.sell", 0, item_id, 1) == []


async def test_explore(world: World) -> None:
    s = await _character(world, 7942)
    uid = s.uid or 0
    with pytest.raises(RpcError):
        await call(s, "explore.getExplore", 1004)  # not open
    switch.open_switches(world, uid, [explore.SWITCH_EXPLORE])
    with pytest.raises(RpcError):
        await call(s, "explore.getExplore", 1004)  # not in a town with the explore NPC
    s.values[city.SESSION_TOWN] = 3
    info = await call(s, "explore.getExplore", 1004)
    assert info["pos"] == [1, 0, 0, 0, 0] and info["items"] == [] and info["matrix_score"] == 0
    _set(world, uid, belly_num=0)
    first = await call(s, "explore.explorePos", 1004, 0, 0)  # the day's first is free
    assert first["ret"] == "ok" and first["item"] != 0
    with pytest.raises(RpcError):
        await call(s, "explore.explorePos", 1004, 0, 0)  # 5000 belly now
    store = (await call(s, "explore.getExplore", 1004))["items"]
    assert len(store) == 1
    _set(world, uid, belly_num=10**7)
    for _ in range(5):
        await call(s, "explore.explorePos", 1004, 0, 0)
    store = (await call(s, "explore.getExplore", 1004))["items"]
    moved = await call(s, "explore.moveToBag", 1004)
    gems = [i for i in store if item.item_type(world, int(i["item_template_id"])) == explore.ITEM_GEM]
    assert len(moved["items"]) == len(store) - len(gems)
    if moved["items"]:
        before = _belly(world, uid)
        assert await call(s, "explore.sell", 1004, [moved["items"][0]["item_id"]]) == "ok"
        assert _belly(world, uid) > before or not trade.can_sell(world, int(moved["items"][0]["item_template_id"]))
    # Keeping only good gems: the rest becomes belly and gem experience at once.
    exp = int(user.get_fields(world, uid, ["gem_exp"])["gem_exp"])
    result = await call(s, "explore.explorePos", 1004, 0, 99)
    assert result["item"] == 0 and (result["trash_belly"] > 0 or result["gem_exp"] > 0)
    assert int(user.get_fields(world, uid, ["gem_exp"])["gem_exp"]) == exp + result["gem_exp"]
