"""Prestige recruits and the captain's skills (``modules/hero.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import hero, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_prestige_hero(world: World) -> None:
    s = await _character(world, 7911)
    uid = s.uid or 0
    htid, config = next((h, c) for h, c in world.table("PRESTIGE_HERO").items()
                        if int(c["group_id"]) == 0 and h not in hero.all_htids(world, uid))
    world.database.update("t_user", {"prestige_num": 0}, [("uid", "=", uid)])
    with pytest.raises(RpcError):
        await call(s, "hero.addPrestigeHero", htid)  # not enough prestige
    user.add_resource(world, uid, "prestige_num", int(config["prestige_num"]))
    assert await call(s, "hero.addPrestigeHero", htid) == "ok"
    assert htid in hero.all_htids(world, uid)
    with pytest.raises(RpcError):
        await call(s, "hero.addPrestigeHero", htid)  # already in the tavern


async def test_learn_and_use_skills(world: World) -> None:
    s = await _character(world, 7912)
    uid = s.uid or 0
    row = hero.master_row(world, uid)
    with pytest.raises(RpcError):
        await call(s, "hero.masterTransfer")  # job change not open
    switch.open_switches(world, uid, [hero.SWITCH_TRANSFER])
    assert (await call(s, "hero.masterTransfer"))["ret"] == "ok"  # the first job is free from level 1
    with pytest.raises(RpcError):
        await call(s, "hero.masterTransfer")  # the second needs level 30
    row = hero.master_row(world, uid)
    assert row["va_hero"]["master"]["transfer_num"] == 1
    config = world.table("MASTER_HEROES_TRANSFER")[int(row["htid"])][1]
    rage = {int(k): int(v) for k, v in config["transfer_rageSkills"].items()}
    learned = row["va_hero"]["master"]["learned_rage_skills"]
    skill, cost = next((k, v) for k, v in rage.items() if k not in learned)
    with pytest.raises(RpcError):
        await call(s, "hero.masterUsingSkill", skill, 0)  # not learned
    before = user.get_fields(world, uid, ["belly_num"])["belly_num"]
    user.add_resource(world, uid, "belly_num", cost)
    assert await call(s, "hero.masterLearnSkill", skill) == "ok"
    assert user.get_fields(world, uid, ["belly_num"])["belly_num"] == before
    assert await call(s, "hero.masterUsingSkill", skill, 0) == "ok"
    prop = await call(s, "hero.getMasterHeroProperty")
    assert prop["using_skill"] == skill and skill in prop["learned_rage_skills"] and prop["hid"] == row["hid"]
    assert "using_skill_num" not in prop
    assert await call(s, "hero.getMaxHp", row["hid"]) > 0
