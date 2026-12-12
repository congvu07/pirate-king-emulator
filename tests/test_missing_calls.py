"""Calls added to modules ported earlier: goodwill skills, exp pills, composing, and small answers."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, hero, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_goodwill_skill(world: World) -> None:
    s = await _character(world, 9401, name="Vivi")
    uid = s.uid or 0
    switch.open_switches(world, uid, [hero.SWITCH_TRANSFER])
    hero.add_new_hero_to_pub(world, uid, 10001)
    await call(s, "hero.recruit", 10001)
    crew = next(r for r in hero.recruited(world, uid).values() if int(r["htid"]) == 10001)
    master = hero.master_row(world, uid)
    table = world.table("CREATURES")[10001][hero.CREATURE_GOOD_WILL_SKILL]
    need, skills = sorted(table.items())[0]
    skill = int(skills[int(master["htid"])])
    with pytest.raises(RpcError):  # goodwill too low
        await call(s, "hero.masterLearnSkillFromOther", crew["hid"], skill)
    crew["va_hero"].setdefault("goodwill", hero.initial_goodwill())["level"] = int(need)
    hero.save(world, crew)
    assert hero.goodwill_skills(world, crew, int(master["htid"])) == [skill]
    assert await call(s, "hero.masterLearnSkillFromOther", crew["hid"], skill) == {"ret": "ok"}
    assert skill in hero.master_row(world, uid)["va_hero"]["master"]["learned_rage_skills"]
    with pytest.raises(RpcError):  # once
        await call(s, "hero.masterLearnSkillFromOther", crew["hid"], skill)


async def test_exp_pill(world: World) -> None:
    s = await _character(world, 9402)
    uid = s.uid or 0
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(120044, 2)
    the_bag.update()
    gid = next(g for g, info in bag.Bag(world, uid).bag_info()[bag.USER].items()
               if info and int(info["item_template_id"]) == 120044)
    master = hero.master_row(world, uid)
    got = await call(s, "expdrugs.addExpbyDrugs", gid, master["hid"])
    assert got["exp"] == 12000 and got["lv"] > 1
    assert bag.Bag(world, uid).item_num_by_template(120044) == 1


async def test_composite(world: World) -> None:
    s = await _character(world, 9403)
    uid = s.uid or 0
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(129102, 1) and the_bag.add_by_template(129103, 1)
    the_bag.update()
    gid, info = next((g, i) for g, i in bag.Bag(world, uid).bag_info()[bag.USER].items()
                     if i and int(i["item_template_id"]) == 129102)
    assert (await call(s, "bag.compositeItem", gid, info["item_id"]))["composite_success"] == "error"  # level 125
    master = hero.master_row(world, uid)
    world.database.update("t_hero", {"level": 125}, [("hid", "=", master["hid"])])
    got = await call(s, "bag.compositeItem", gid, info["item_id"])
    assert got["composite_success"] == "ok" and got["item_get"] == {70617: 1}
    assert bag.Bag(world, uid).item_num_by_template(70617) == 1
    assert bag.Bag(world, uid).item_num_by_template(129103) == 0


async def test_small_answers(world: World) -> None:
    s = await _character(world, 9404)
    assert await call(s, "dress.compose", 1) == {"error": "ok"}
    assert "bid=5" in await call(s, "battle.getRecordUrl", 5)
    assert await call(s, "smelting.refreshArtificer") is None
    assert (await call(s, "reward.getGift", 1, 1))["ret"] == "id_err"
    assert await call(s, "payback.executeAllPayBack", []) == {"ret_status": -1}
    assert await call(s, "payback.executeAllPayBack", [3]) == {"ret_status": -2}
    assert await call(s, "mergeserver.getCompensation") == []
    assert user.master_level(world, s.uid or 0) >= 1


async def test_payback(world: World) -> None:
    import time

    s = await _character(world, 9405)
    uid = s.uid or 0
    now = int(time.time())
    for pid, va in ((1, {"type": 0, "belly": 100, "gold": 5, "item_ids": {70617: 1}}),
                    (2, {"type": 1, "belly": 10, "experience": 2})):
        world.database.insert("t_pay_back_info", {"payback_id": pid, "time_start": now - 60 - pid, "time_end": now + 60,
                                                  "isopen": 1, "va_payback_info": va})
    assert set(await call(s, "payback.getCurAvailablePayBackIds")) == {1, 2}
    before = user.get_fields(world, uid, ["belly_num", "gold_num"])
    level = user.master_level(world, uid)
    got = await call(s, "payback.executeAllPayBack", [1, 2])
    assert got["ret_status"] == 1 and got["belly"] == 100 + 10 * level and got["gold"] == 5
    assert got["experience"] == 2 * level and got["baginfo"]
    after = user.get_fields(world, uid, ["belly_num", "gold_num"])
    assert int(after["gold_num"]) - int(before["gold_num"]) == 5
    assert bag.Bag(world, uid).item_num_by_template(70617) == 1
    assert await call(s, "payback.executeAllPayBack", [1, 2]) == {"ret_status": -3}
    assert await call(s, "payback.getCurAvailablePayBackIds") == {}
