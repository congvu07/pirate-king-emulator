"""Sea souls (``modules/seasoul.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, hero, seasoul, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_closed_until_the_switch(world: World) -> None:
    s = await _character(world, 9901)
    with pytest.raises(RpcError):
        await call(s, "seasoul.getInfo")


async def test_open_and_learn(world: World) -> None:
    s = await _character(world, 9902)
    uid = s.uid or 0
    switch.open_switches(world, uid, [seasoul.SWITCH_SEA_SOUL])
    info = await call(s, "seasoul.getInfo")
    assert info == {"curSeasoul": 10000, "curPalaceBigs": [1], "finishedPalaces": [], "finishedStarfishes": []}

    stars = world.table("STAR_FISH")
    got = await call(s, "seasoul.openMultiStarfish", 110103)  # the first three starfishes
    assert got["ret"] == 1 and got["finishedStarfishes"] == [110101, 110102, 110103]
    spent = sum(int(stars[i][5]) for i in (110101, 110102, 110103))
    assert seasoul.load(world, uid)["seasoul_num"] == 10000 - spent
    with pytest.raises(RpcError):
        await call(s, "seasoul.openMultiStarfish", 210101)  # not in this big palace

    got = await call(s, "seasoul.openMultiPalace", 102)  # finishes palaces 101 and 102
    assert got["finishedPalaces"] == [101, 102] and got["finishedStarfishes"] == []
    with pytest.raises(RpcError):
        await call(s, "seasoul.openPalaceBig")  # 8 palaces left

    seasoul.add_points(world, uid, 10**7)
    got = await call(s, "seasoul.openMultiPalace", 110)  # the big palace: palace 110 teaches a normal skill
    assert len(got["finishedPalaces"]) == 10
    master = hero.master_row(world, uid)
    skill = world.table("PALACE")[110]["normalSkill"][int(master["htid"])]
    assert skill in master["va_hero"]["master"]["learned_normal_skills"]

    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(seasoul.EARLY_ITEM, 1)
    the_bag.update()
    got = await call(s, "seasoul.openPalaceBig")  # level 104 needed: the item opens it
    assert got["ret"] == 1 and got["curPalaceBigs"] == [1, 2] and got["finishedPalaces"] == []
    assert bag.Bag(world, uid).item_num_by_template(seasoul.EARLY_ITEM) == 0


async def test_compose(world: World) -> None:
    s = await _character(world, 9903)
    uid = s.uid or 0
    switch.open_switches(world, uid, [seasoul.SWITCH_SEA_SOUL])
    the_bag = bag.Bag(world, uid)
    for stone in seasoul.STONES[:2]:
        assert the_bag.add_by_template(stone, 3)
    the_bag.update()
    world.database.update(user.TABLE, {"gold_num": 250}, [("uid", "=", uid)])
    got = await call(s, "seasoul.composeSeasoul", 1)  # 3 purple stones missing: 300 gold
    assert got == {"ret": 0}
    assert bag.Bag(world, uid).item_num_by_template(seasoul.STONES[0]) == 3  # nothing taken
    world.database.update(user.TABLE, {"gold_num": 300}, [("uid", "=", uid)])
    got = await call(s, "seasoul.composeSeasoul", 1)
    assert got["ret"] == 1 and got["addnum"] == 100
    assert seasoul.load(world, uid)["seasoul_num"] == 10100
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == 0
