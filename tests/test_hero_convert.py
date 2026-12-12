"""Hero conversion (``hero.convert``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import haki, hero, soul, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_convert(world: World) -> None:
    s = await _character(world, 8019, name="Crocus")
    uid = s.uid or 0
    hero.add_new_hero_to_pub(world, uid, 10008)
    await call(s, "hero.recruit", 10008)
    row = next(r for r in hero.recruited(world, uid).values() if int(r["htid"]) == 10008)
    hid = int(row["hid"])
    row["level"], row["rebirthNum"] = 70, 2
    hero.save(world, row)
    world.database.update(user.TABLE, {"experience_num": 30000}, [("uid", "=", uid)])
    with pytest.raises(RpcError):  # 2000 blue souls needed
        await call(s, "hero.convert", hid)
    assert int(user.get_fields(world, uid, ["experience_num"])["experience_num"]) == 30000  # rolled back
    souls = soul.load(world, uid)
    souls["blue"] = 2500
    soul.save(world, souls)
    assert await call(s, "hero.convert", hid) == "ok"
    converted = hero.get_row(world, hid)
    assert converted is not None and int(converted["htid"]) == 30048 and int(converted["level"]) == 70
    assert converted["va_hero"]["convert_from"] == [10008]
    assert soul.load(world, uid)["blue"] == 500
    assert int(user.get_fields(world, uid, ["experience_num"])["experience_num"]) == 10000
    va = user._va_user(world, uid)
    assert 30048 in va["heroes"] and 10008 not in va["heroes"] and va["convert_heroes"] == [10008]
    assert await call(s, "hero.getConvertHeroes") == [10008]
    with pytest.raises(RpcError):  # 30048 has no further form
        await call(s, "hero.convert", hid)


async def test_haki_convert(world: World) -> None:
    s = await _character(world, 8020, name="Laboon")
    uid = s.uid or 0
    switch.open_switches(world, uid, [haki.SWITCH_HAKI])
    hero.add_new_hero_to_pub(world, uid, 10021)
    await call(s, "hero.recruit", 10021)
    row = next(r for r in hero.recruited(world, uid).values() if int(r["htid"]) == 10021)
    row["level"] = 169
    hero.save(world, row)
    with pytest.raises(RpcError):  # level 170 needed
        await call(s, "haki.convert", 10021)
    row["level"] = 170
    hero.save(world, row)
    assert await call(s, "haki.convert", 10021) is None  # haki level 24: rpcfw counted at least 30
    converted = hero.get_row(world, int(row["hid"]))
    assert converted is not None and int(converted["htid"]) == 38152
    assert 38152 in user._va_user(world, uid)["heroes"]
    with pytest.raises(RpcError):
        await call(s, "haki.convert", hero.master_row(world, uid)["htid"])


async def test_copy_needed(world: World) -> None:
    from pirate_king_server.modules import herocopy

    s = await _character(world, 8021, name="Kaku")
    uid = s.uid or 0
    copy_id = next(int(c["copy"]) for c in world.table("HERO_CONVERT").values() if int(c["copy"]))
    assert not herocopy.is_copy_over(world, uid, copy_id)
    enemy_num = int(world.table("HERO_COPY")[copy_id]["enemy_num"])
    row = {"uid": uid, "copy_id": copy_id, "is_over": 0, "coins": 0, "buy_coin_times": 0,
           "va_copy_info": {"progress": [], "defeat_id_times": {i: 1 for i in range(enemy_num - 1)}}}
    herocopy.save(world, row)
    assert not herocopy.is_copy_over(world, uid, copy_id)  # one army left
    row["is_over"] = 1
    herocopy.save(world, row)
    assert herocopy.is_copy_over(world, uid, copy_id)
