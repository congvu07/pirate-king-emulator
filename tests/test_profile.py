"""Small ``user.*`` calls (``modules/profile.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def _field(world: World, uid: int, name: str) -> int:
    return int(user.get_fields(world, uid, [name])[name])


async def test_purchases_and_settings(world: World) -> None:
    s = await _character(world, 7981)
    uid = s.uid or 0
    world.database.update("t_user", {"belly_num": 1000, "gold_num": 500, "blood_package": 0, "group_id": 0, "vip": 0},
                          [("uid", "=", uid)])
    assert await call(s, "user.buyBloodPackage", 120) == "ok"  # 3 belly (50 HP each)
    assert _field(world, uid, "belly_num") == 997 and _field(world, uid, "blood_package") == 120

    world.database.update("t_user", {"cur_execution": 10}, [("uid", "=", uid)])
    execution = user.current_execution(world, uid)
    assert await call(s, "user.buyExecution", 2) == "ok"  # VIP 0: 20 gold each, 5 a day
    assert _field(world, uid, "gold_num") == 460 and user.current_execution(world, uid) == execution + 2
    assert await call(s, "user.buyExecution", 4) == "overflow"

    with pytest.raises(RpcError):
        await call(s, "user.openHeroPos", 1)  # place 0 first
    assert await call(s, "user.openHeroPos", 0) == "ok"
    assert _field(world, uid, "gold_num") == 410

    gem_exp = _field(world, uid, "gem_exp")
    world.database.update("t_user", {"gold_num": 1000}, [("uid", "=", uid)])
    assert await call(s, "user.buyGemExp", 1) == "ok"
    assert _field(world, uid, "gem_exp") == gem_exp + 100000 and _field(world, uid, "gold_num") == 550

    joined = await call(s, "user.setGroup", 0)
    assert joined["gold"] == 100 and joined["group_id"] in (1, 2, 3)
    with pytest.raises(RpcError):
        await call(s, "user.setGroup", 2)  # only once
    assert await call(s, "user.updateMsg", "Ahoy <crew>") == "Ahoy &lt;crew&gt;"
    assert await call(s, "user.showDress", 0) == "ok" and _field(world, uid, "show_dress") == 0


async def test_rankings_and_profiles(world: World) -> None:
    a, b = await _character(world, 7982, name="Zoro"), await _character(world, 7983, name="Nami")
    world.database.update("t_user", {"prestige_num": 0}, [])
    world.database.update("t_user", {"prestige_num": 500}, [("uid", "=", b.uid)])
    top = await call(a, "user.getTop", "prestige", 0, 10)
    assert top[0]["uid"] == b.uid and top[0]["uname"] == "Nami" and top[0]["prestige_num"] == 500
    assert await call(b, "user.getSelfOrder", "prestige") == 1
    levels = await call(a, "user.getTop", "level", 0, 10)
    assert {e["uid"] for e in levels} >= {a.uid, b.uid}
    assert await call(a, "user.unameToUid", "Nami") == b.uid
    assert (await call(a, "user.getSimpleInfo", b.uid))["uname"] == "Nami"
    other = await call(a, "user.getOtherUserRctHeroes", b.uid)
    assert other["uname"] == "Nami" and len(other["recruit_heroes"]) >= 1
    assert "armingInfo" in await call(a, "user.getTopUserInfo", b.uid)
    world.database.update("t_user", {"achieve_point": 0, "copy_id": 0}, [])
    assert await call(a, "user.getTop", "achieve", 0, 10) == [] and await call(a, "user.getSelfOrder", "copy") == 0
    world.database.update("t_user", {"achieve_point": 30, "last_achieve_time": 5}, [("uid", "=", a.uid)])
    world.database.update("t_user", {"achieve_point": 30, "last_achieve_time": 9}, [("uid", "=", b.uid)])
    ranked = await call(a, "user.getTop", "achieve", 0, 10)
    assert [e["uid"] for e in ranked] == [a.uid, b.uid] and ranked[0]["achieve_point"] == 30
    assert await call(b, "user.getSelfOrder", "achieve") == 2
    world.database.update("t_user", {"copy_id": 3, "last_copy_time": 1}, [("uid", "=", b.uid)])
    assert (await call(a, "user.getTop", "copy", 0, 10))[0]["uid"] == b.uid
    assert await call(b, "user.getSelfOrder", "copy") == 1


async def test_fight_force(world: World) -> None:
    from pirate_king_server.battle.hero import fight_force, user_formation

    s = await _character(world, 7984, name="Usopp")
    uid = s.uid or 0
    heroes = [f for f in user_formation(world, uid) if f is not None]
    force = fight_force(world, uid)
    assert force == sum(h.fight_force() for h in heroes) and force > int(sum(h.max_hp() for h in heroes) / 10)
    assert (await call(s, "user.getTopUserInfo", uid))["fight_force"] == force
