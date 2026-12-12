"""Star charts (``modules/astrolabe.py``)."""

from __future__ import annotations

import time

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import astrolabe, hero, switch, user
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World


async def _ready(world: World, pid: int) -> Session:
    s = await _character(world, pid)
    switch.open_switches(world, s.uid or 0, [astrolabe.SWITCH_ASTROLABE])
    return s


def _fields(world: World, uid: int, *names: str) -> list[int]:
    row = user.get_fields(world, uid, list(names))
    return [int(row[n]) for n in names]


async def test_closed_until_the_switch(world: World) -> None:
    s = await _character(world, 9001)
    with pytest.raises(RpcError):
        await call(s, "astrolabe.askInitInfo")


async def test_main_chart_and_stones(world: World) -> None:
    s = await _ready(world, 9002)
    uid = s.uid or 0
    info = await call(s, "astrolabe.askInitInfo")
    assert info["basic_ast_lev"] == 0 and info["talent_ast_id"] == 0 and info["stone_num"] == 0
    assert info["belly_count"] == 1 and info["vip_count"] == 0 and info["can_get_exp"] == 1
    assert set(info["ast_status"]) == set(world.table("ASTROLABE_TRAYDOWNER")) and info["cons_status"] == {}
    assert await call(s, "astrolabe.askLevelUpMain") == {}  # no stones

    world.database.update(user.TABLE, {"belly_num": 200000}, [("uid", "=", uid)])
    bought = await call(s, "astrolabe.askBuyStone", astrolabe.BUY_BELLY)
    assert bought == {"stone_num": 500, "belly_count": 0, "vip_count": 0}
    assert _fields(world, uid, "belly_num") == [100000]
    assert await call(s, "astrolabe.askBuyStone", astrolabe.BUY_BELLY) is None  # once a day
    gold = _fields(world, uid, "gold_num")[0]
    assert (await call(s, "astrolabe.askBuyStone", astrolabe.BUY_GOLD))["stone_num"] == 625
    assert _fields(world, uid, "gold_num")[0] == gold - 50

    got = await call(s, "astrolabe.askLevelUpMain")
    assert got["basic_ast_lev"] == 1 and got["stone_num"] == 605  # star 1 costs 20
    assert set(got["activeTray"]) == set(world.table("ASTROLABE_TRAYDOWNER"))
    await call(s, "astrolabe.askLevelUpMain")
    assert (await call(s, "astrolabe.askInitInfo"))["stone_num"] == 575
    row = astrolabe._main(world, uid)
    assert row is not None and row["ast_lev"] == 2 and row["all_levlup_exp"] == 50

    # Daily experience.
    exp = astrolabe.daily_exp(2)
    got = await call(s, "astrolabe.askObtainTodayExp")
    assert got["add_exp"] == exp > 0
    assert await call(s, "astrolabe.askObtainTodayExp") == {}  # once a day
    assert (await call(s, "astrolabe.askInitInfo"))["can_get_exp"] == 0

    # Saved belly buys.
    world.database.update(astrolabe.STONE_TABLE, {"belly_time": int(time.time()) - 3 * 86400},
                          [("uid", "=", uid)])
    assert astrolabe.stones(world, uid)["belly_count"] == 3


def test_daily_exp() -> None:
    assert astrolabe.daily_exp(200) == 253200 and astrolabe.daily_exp(210) == 254000
    assert astrolabe.daily_exp(0) == 10


async def test_talent_chart(world: World) -> None:
    s = await _ready(world, 9003)
    uid = s.uid or 0
    await call(s, "astrolabe.askInitInfo")
    # Star 2001 (chart 2) needs the main chart at 100 and 7 transfers.
    world.database.update(astrolabe.AST_TABLE, {"ast_lev": 100}, [("uid", "=", uid), ("ast_type", "=", 0)])
    assert (await call(s, "astrolabe.askInitInfo"))["ast_status"][2] == astrolabe.NOT_ACTIVE
    master = hero.master_row(world, uid)
    master["va_hero"].setdefault("master", {})["transfer_num"] = 7
    world.database.update("t_hero", {"va_hero": master["va_hero"]}, [("hid", "=", master["hid"])])
    assert (await call(s, "astrolabe.askInitInfo"))["ast_status"][2] == astrolabe.CAN_ACTIVE

    assert await call(s, "astrolabe.askEquipTalentAst", 2) == {}  # not lit yet
    page = await call(s, "astrolabe.askSwitchTalentAst", 2)
    assert page["cons_status"][2001] == astrolabe.OK_ACTIVE and page["cons_status"][2002] == astrolabe.NOT_ACTIVE
    assert astrolabe._talent(world, uid, 2)["ast_stat"] == astrolabe.OK_ACTIVE
    assert await call(s, "astrolabe.askEquipTalentAst", 2) == {"talent_ast_id": 2, "skill_stat": 0}
    assert astrolabe.current_talent_id(world, uid) == 2
    assert hero.master_row(world, uid)  # still readable

    astrolabe.add_stone(world, uid, 200)
    master_level = user.master_level(world, uid)
    got = await call(s, "astrolabe.askLevelUpCons", 2001)
    assert got["newLevel"] == 1 and got["stone_num"] == 170  # 30 stones, then 90
    assert got["activeStart"] == {2002: astrolabe.NOT_ACTIVE}  # needs 2001 at level 2
    got = await call(s, "astrolabe.askLevelUpCons", 2001)
    assert got["newLevel"] == 2 and got["activeStart"] == {2002: astrolabe.CAN_ACTIVE}, master_level
    assert 200 - got["stone_num"] == 120

    # Reset: free with cost 3; the stones come back and 2002 locks again.
    reset = await call(s, "astrolabe.resetTalentAst", 2, 3)
    assert reset["addstone"] == 120 and reset["curstone"] == 200
    assert reset["consstatus"][2001] == astrolabe.OK_ACTIVE and reset["consstatus"][2002] == astrolabe.NOT_ACTIVE
    assert astrolabe.cons_levels(world, uid, [2001]) == {2001: 0}
    assert await call(s, "astrolabe.resetTalentAst", 2, 3) == {}  # nothing to give back

    await call(s, "astrolabe.askUnEquipTalentAst", 2)
    assert astrolabe.current_talent_id(world, uid) == 0
