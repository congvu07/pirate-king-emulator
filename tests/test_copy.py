"""The campaign (copies): opening, fighting armies, progress, rewards and prize chests."""

from __future__ import annotations

import base64
from typing import Any

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import battle, copy, hero, user
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World


async def _ready(world: World, pid: int, level: int = 60) -> tuple[Session, int]:
    """A character with copy 1 open, army 16 already beaten and a strong main character."""
    s = await _character(world, pid)
    uid = s.uid
    assert uid is not None
    copy.check_task_open_copy(world, uid, 17)  # quest 17 opens copy 1
    copies = copy.Copies(world, uid)
    copies.copies[1]["va_copy_info"]["defeat_id_times"][16] = 1
    copies.save(1)
    master = hero.master_row(world, uid)
    master["level"] = level
    master["curHp"] = hero.max_hp(world, master)
    hero.save(world, master)
    return s, uid


async def test_quest_opens_copy_and_lists_it(world: World) -> None:
    s, uid = await _ready(world, 7201)
    assert world.database.select_one("t_user", ["copy_id"], [("uid", "=", uid)])["copy_id"] == 1
    assert await call(s, "copy.getAllCopiesID") == [1]
    latest = await call(s, "copy.getUserLatestCopyInfo")
    assert latest["copyInfo"]["copy_id"] == 1 and latest["rpEnemies"] == []
    assert await call(s, "copy.getCopiesInfoByCopyChooseID", 1) == {1: latest["copyInfo"]}
    assert await call(s, "copy.getCopiesInfoByCopyChooseID", 2) is False
    assert await call(s, "copy.enterCopy", 1) == "ok"
    assert await call(s, "copy.isEnemyDefeated", 16) == 1
    assert await call(s, "copy.getEnemiesDefeatNum", [16, 17]) == {16: 1, 17: 0}


async def test_attack_wins_and_moves_on(world: World) -> None:
    s, uid = await _ready(world, 7202)
    world.database.update("t_user", {"vip": 0}, [("uid", "=", uid)])  # VIP characters have no cooldown
    before = user.get_fields(world, uid, ["belly_num", "experience_num"])
    ret = await call(s, "copy.attack", 1, 17)
    assert ret["appraisal"] <= battle.APPRAISAL["D"], ret["appraisal"]
    record = battle.decode_record(base64.b64decode(ret["fightRet"]))
    assert record["team2"]["uid"] == 17 and record["type"] == copy.BATTLE_TYPE_COPY
    reward: dict[str, Any] = ret["reward"]
    assert reward["exp"] == 80 and "item" not in reward["equip"]
    master = hero.master_row(world, uid)
    assert reward["arrHero"][master["hid"]]["add_exp"] == 80
    info = copy.Copies(world, uid).get(1)
    assert info is not None
    va = info["va_copy_info"]
    assert va["defeat_id_times"][17] == 1 and 18 in va["progress"] and va["id_appraisal"][17] == ret["appraisal"]
    after = user.get_fields(world, uid, ["belly_num", "experience_num", "fight_cdtime"])
    assert after["fight_cdtime"] == ret["cd"] > 0
    assert after["belly_num"] >= before["belly_num"]
    # The first win is ranked and its replay kept.
    lists = await call(s, "copy.getReplayList", 17)
    assert lists["rankList"][0]["uid"] == uid and lists["replayList"][0]["uname"] == "Luffy"
    # The cooldown stops a second fight at once, and gold clears it.
    assert await call(s, "copy.attack", 1, 17) == "cd"
    assert await call(s, "copy.clearFightCdByGold") >= 1
    # VIP characters fight again at once (invented, docs/progress.md).
    world.database.update("t_user", {"vip": 1}, [("uid", "=", uid)])
    assert isinstance(await call(s, "copy.attack", 1, 17), dict)
    assert isinstance(await call(s, "copy.attack", 1, 17), dict)


async def test_refusals(world: World) -> None:
    s, uid = await _ready(world, 7203)
    world.database.update("t_user", {"fight_cdtime": 0}, [("uid", "=", uid)])
    for args in ((1, 19), (2, 17), (1, 18)):  # 19 needs 18 first; 17 is not in copy 2; 18 is a story fight
        with pytest.raises(RpcError):
            await call(s, "copy.attack", *args)
    # A hurt hero with an empty blood package: "hp", and nothing is used up.
    master = hero.master_row(world, uid)
    master["curHp"] = 1
    hero.save(world, master)
    world.database.update("t_user", {"blood_package": 0}, [("uid", "=", uid)])
    assert await call(s, "copy.attack", 1, 17) == "hp"
    assert hero.master_row(world, uid)["curHp"] == 1
    # Prize chests need the score.
    assert await call(s, "copy.getPrize", 1, 0) == "err"


async def test_passing_a_copy_and_opening_chests(world: World) -> None:
    s, uid = await _ready(world, 7204)
    copies = copy.Copies(world, uid)
    data = copies.copies[1]
    data["va_copy_info"]["defeat_id_times"] = {a: 1 for a in range(16, 32)}  # all but the last of 17 armies
    copies.save(1)
    assert copy.is_copy_over(world, copy.Copies(world, uid), 1) == "no"
    copies = copy.Copies(world, uid)
    copies.copies[1]["va_copy_info"]["defeat_id_times"][32] = 1
    assert copy.is_copy_over(world, copies, 1) == "yes"
    assert copies.copies[1]["raid_times"] == 1 and copies.copies[1]["score"] == 20
    assert copy.is_copy_over(world, copies, 1) == "already"
    copies.save(1)
    belly = user.get_fields(world, uid, ["belly_num"])["belly_num"]
    grids = await call(s, "copy.getPrize", 1, 0)  # chest 0 needs 10 points: 13000 belly, 1500 experience
    assert isinstance(grids, dict)
    assert user.get_fields(world, uid, ["belly_num"])["belly_num"] == belly + 13000
    assert await call(s, "copy.getPrize", 1, 0) == "err"  # opened once
    assert await call(s, "copy.getPrize", 1, 1) == "err"  # needs 40


def test_victory_conditions_and_execution(world: World) -> None:
    assert copy.victory_conditions(world, 17) == {}
    assert user.calc_execution(0, 5, now=1200) == (1200, 15)
    assert user.calc_execution(0, user.MAX_EXECUTION, now=1200) == (1200, user.MAX_EXECUTION)


async def test_story_fight_uses_its_own_formation(world: World) -> None:
    s, uid = await _ready(world, 7205)
    copies = copy.Copies(world, uid)
    copies.copies[1]["va_copy_info"]["defeat_id_times"][17] = 1
    copies.save(1)
    master = hero.master_row(world, uid)
    slots = [0] * 9
    with pytest.raises(RpcError):  # slot 4 is the player's, so it cannot stay empty
        await call(s, "copy.attack", 1, 18, 623, slots)
    slots[4] = master["hid"]
    ret = await call(s, "copy.attack", 1, 18, 623, slots)
    record = battle.decode_record(base64.b64decode(ret["fightRet"]))
    fighters = {h["hid"] for h in record["team1"]["arrHero"]}
    assert fighters == {master["hid"], 3006231}  # the story's own ally fights beside the main character
