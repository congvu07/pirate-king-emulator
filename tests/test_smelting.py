"""Smelting (``modules/smelting.py``)."""

from __future__ import annotations

import time

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import smelting, switch, user
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World


async def _ready(world: World, pid: int) -> Session:
    s = await _character(world, pid)
    switch.open_switches(world, s.uid or 0, [smelting.SWITCH_EQUIPMENT])
    return s


def _rolls(monkeypatch: pytest.MonkeyPatch, value: int) -> None:
    """Every chance roll answers ``value`` (0: critical, lucky and a craftsman; 10000: none)."""
    monkeypatch.setattr(smelting, "_roll", lambda: value)


async def test_closed_until_the_switch(world: World) -> None:
    s = await _character(world, 8901)
    with pytest.raises(RpcError):
        await call(s, "smelting.getSmeltingInfo")


async def test_ten_smeltings_make_a_ring(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 8902)
    uid = s.uid or 0
    info = await call(s, "smelting.getSmeltingInfo")
    assert info["last_smelt_times"] == 50 and info["artificer_leave_time"] > time.time()
    _rolls(monkeypatch, smelting.LITTLE_WHITE_PERCENT)  # plain smeltings
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    once = await call(s, "smelting.smeltingOnce", smelting.TYPE_BELLY, smelting.TYPE_RING)
    assert once == {"quality_1": 250, "isLucky": 0, "artID": 0, "isCritical": 0}
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) == belly - 500
    assert (await call(s, "smelting.getSmeltingInfo"))["last_smelt_times"] == 49
    with pytest.raises(RpcError):  # not ready yet
        await call(s, "smelting.getSmeltingItem", smelting.TYPE_RING)
    for _ in range(9):
        await call(s, "smelting.smeltingOnce", smelting.TYPE_BELLY, smelting.TYPE_RING)
    with pytest.raises(RpcError):  # the 11th must wait for the item
        await call(s, "smelting.smeltingOnce", smelting.TYPE_BELLY, smelting.TYPE_RING)
    info = smelting.load(world, uid)
    assert info["smelt_times_1"] == 10 and info["quality_1"] == 2500
    made = await call(s, "smelting.getSmeltingItem", smelting.TYPE_RING)
    assert made["itemInfo"]["item"]["item_id"] and made["itemInfo"]["bag"]
    assert made["integral"] == {"red": 0, "purple": 0}  # 2500 is below the first star grade
    info = smelting.load(world, uid)
    assert info["smelt_times_1"] == 0 and info["quality_1"] == 0


async def test_critical_lucky_and_craftsmen(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 8903)
    uid = s.uid or 0
    _rolls(monkeypatch, 0)
    once = await call(s, "smelting.smeltingOnce", smelting.TYPE_BELLY, smelting.TYPE_CLOAK)
    assert once["isCritical"] == 1 and once["isLucky"] == 1 and once["artID"]
    info = smelting.load(world, uid)
    assert info["smelt_times"] == 0  # lucky: the day's smelting is kept
    hired = info["va_smelt_info"]["artificers"]
    assert [h["id"] for h in hired] == [once["artID"]]
    # the craftsmen leave when the 3 days are up
    world.database.update(smelting.TABLE, {"artificer_time": int(time.time()) - 10}, [("uid", "=", uid)])
    world.database.update("t_global", {"value_2": int(time.time()) - 1}, [("sq_id", "=", smelting.ARTIFICER_SQ_NO)])
    assert smelting.load(world, uid)["va_smelt_info"]["artificers"] == []


async def test_invite_exchange_and_all(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 8904)
    uid = s.uid or 0
    world.database.update(user.TABLE, {"vip": 0}, [("uid", "=", uid)])  # characters here start at VIP 9
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    assert await call(s, "smelting.inviteArtificer") > 0
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - 20
    with pytest.raises(RpcError):  # once a day at VIP 0
        await call(s, "smelting.inviteArtificer")

    template_id, config = next(iter(world.table("SCORE_EXCHANGE")["exchange_ring_magic"].items()))
    with pytest.raises(RpcError):
        await call(s, "smelting.integralExchange", template_id)
    smelting.add_integral(world, uid, int(config["integral"]), 0)
    assert (await call(s, "smelting.integralExchange", template_id))["type"] == 1
    assert smelting.load(world, uid)["va_smelt_info"]["integral"]["red"] == 0

    with pytest.raises(RpcError):  # needs VIP or level 85
        await call(s, "smelting.smeltingAll", smelting.TYPE_BELLY, smelting.TYPE_RING)
    world.database.update(user.TABLE, {"vip": 6}, [("uid", "=", uid)])
    _rolls(monkeypatch, smelting.LITTLE_WHITE_PERCENT)
    done = await call(s, "smelting.smeltingAll", smelting.TYPE_BELLY, smelting.TYPE_RING)
    # 50 smeltings: 4 rings made, the 5th ready (the loop stops when the smeltings run out, as rpcfw)
    assert len(done["itemInfo"]["item"]) == 4 and smelting.load(world, uid)["smelt_times_1"] == 10
    assert (await call(s, "smelting.getSmeltingInfo"))["last_smelt_times"] == 0


async def test_star_items(world: World) -> None:
    from pirate_king_server.modules import bag, treasure

    s = await _ready(world, 8905)
    uid = s.uid or 0
    switch.open_switches(world, uid, [treasure.SWITCH_TREASURE])
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(74002, 2) and the_bag.add_by_template(74001, 1)
    the_bag.update()
    grids = {int(r["item_template_id"]): (gid, iid) for gid, iid in the_bag.bags[bag.USER].items()
             if (r := bag.item.get(world, iid)) is not None}
    gid, iid = grids[74002]
    assert (await call(s, "bag.useItem", gid, iid, 2))["use_success"] is True
    assert smelting.load(world, uid)["va_smelt_info"]["integral"] == {"red": 50, "purple": 0}
    gid, iid = grids[74001]
    assert (await call(s, "bag.useItem", gid, iid, 1))["use_success"] is True
    info = treasure.load(world, uid)["va_treasure"]
    assert info["red_score"] == 25 and info["purple_score"] == 25  # rpcfw's shared key: both colours
