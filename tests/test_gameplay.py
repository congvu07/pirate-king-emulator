"""Bag, heroes and quests, end to end through the RPC layer (skipped when the extracted server is absent)."""

from __future__ import annotations

from typing import Any

import pytest
from test_user import call, new_session, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, hero, item, task
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World


async def _character(world: World, pid: int, utid: int = 2, name: str = "Luffy") -> Session:
    s = new_session(world)
    await call(s, "user.login", pid)
    await call(s, "user.createUser", utid, name)
    (user,) = await call(s, "user.getUsers")
    assert await call(s, "user.userLogin", user["uid"]) == "ok"
    return s


def _pushes(s: Session) -> list[tuple[str, Any]]:
    sent: list[tuple[str, Any]] = []

    async def push(name: str, ret: Any) -> None:
        sent.append((name, ret))

    s.push = push
    return sent


async def test_first_login_gives_clothes_and_first_quest(world: World) -> None:
    s = await _character(world, 30001)
    (master,) = await call(s, "hero.getRecruitHeroes")
    assert master["htid"] == 11001 and "uid" not in master
    clothes = master["armingInfo"][hero.ARMING_CLOTHING_POSITION]
    assert clothes["item_template_id"] == task.INIT_CLOTHING_TID
    assert all(info == {} for pos, info in master["armingInfo"].items() if pos != hero.ARMING_CLOTHING_POSITION)
    assert master["curHp"] >= hero.max_hp(world, hero.master_row(world, s.uid or 0)) > 0

    quests = await call(s, "task.getAllTask")
    (first,) = quests["accept"]
    assert first["taskId"] == task.INIT_TASK_ID and first["status"] == task.Status.CAN_SUBMIT  # "find an NPC"
    assert quests["complete"] == []
    assert all(q["taskId"] != 16 for q in quests["canAccept"])  # given by quest 15 as a reward


async def test_hand_in_quest(world: World) -> None:
    s = await _character(world, 30002)
    before = (await call(s, "user.getUser"))["belly_num"]
    result = await call(s, "task.complete", task.INIT_TASK_ID)
    assert result["ret"] == "ok"
    res = result["res"]
    reward = world.table("TASKS")[task.INIT_TASK_ID]["reward"]["type"]
    assert res["user"]["belly_num"] == before + reward[task.RewardType.BELLY]
    assert res["heroes"][0]["hid"] == hero.master_row(world, s.uid or 0)["hid"]
    assert [t["taskId"] for t in res["task"]["accept"]] == [16]  # the follow-up is taken straight away
    assert [t["taskId"] for t in res["task"]["complete"]] == [task.INIT_TASK_ID]

    quests = await call(s, "task.getAllTask")
    assert [q["taskId"] for q in quests["complete"]] == [task.INIT_TASK_ID]
    assert task.INIT_TASK_ID not in {q["taskId"] for q in quests["accept"]}
    # Completing a quest a second time is refused.
    assert (await call(s, "task.complete", task.INIT_TASK_ID))["ret"] == "not_exist"
    # Quest 15 no longer opens haki (54): it opens at its handbook level (switch.SWITCH_MOVES).
    assert 54 not in await call(s, "user.getSwitch")


async def test_operate_quest_progress_is_pushed(world: World) -> None:
    s = await _character(world, 30003)
    uid = s.uid or 0
    tasks = world.table("TASKS")
    recruit_quest = next(
        tid for tid, t in tasks.items()
        if t["taskType"] == task.CompleteType.OPERATE and task.OPERATE_RECRUIT in t["complete"]
    )
    # Take the quest directly (its prerequisites are not what this test is about).
    book = task.QuestBook(world, uid)
    entry = book.unaccept.pop(recruit_quest, None) or book.can_accept.pop(recruit_quest)
    book._take(recruit_quest, entry)

    sent = _pushes(s)
    pub = await call(s, "hero.getPubHeroes")
    htid = pub[0]["htid"]
    recruited = await call(s, "hero.recruit", htid)
    assert recruited["htid"] == htid and recruited["status"] == hero.STATUS_RECRUIT
    assert recruited["curHp"] > 0 and recruited["va_hero"] == {"goodwill": hero.initial_goodwill()}
    (name, update) = sent[-1]
    assert name == task.PUSH_METHOD
    (changed,) = [t for t in update["accept"] if t["taskId"] == recruit_quest]
    assert {"type": task.DataType.OPERATE, "key": task.OPERATE_RECRUIT, "value": 1} in changed["va_task"]

    assert htid in {h["htid"] for h in await call(s, "hero.getRecruitHeroes")}
    assert htid not in {h["htid"] for h in await call(s, "hero.getPubHeroes")}
    assert (await call(s, "hero.fire", htid))["ret"] == "ok"
    assert htid in {h["htid"] for h in await call(s, "hero.getPubHeroes")}


async def test_equipment_moves_between_bag_and_hero(world: World) -> None:
    s = await _character(world, 30004)
    uid = s.uid or 0
    master = hero.master_row(world, uid)
    pos = hero.ARMING_CLOTHING_POSITION
    clothes = master["va_hero"]["arming"][pos]

    gid = await call(s, "hero.removeArming", master["hid"], pos)
    assert gid == bag.Bag(world, uid).grid_id(clothes) > 0
    assert hero.master_row(world, uid)["va_hero"]["arming"][pos] == item.NO_ITEM
    info = await call(s, "bag.bagInfo")
    assert info["user_bag"][gid]["item_id"] == clothes

    # Clothes do not fit the weapon slot.
    assert await call(s, "hero.addArming", master["hid"], 1, clothes) == {"add_success": False, "gid": 0}
    result = await call(s, "hero.addArming", master["hid"], pos, clothes)
    assert result == {"add_success": True, "gid": gid}
    assert hero.master_row(world, uid)["va_hero"]["arming"][pos] == clothes
    assert bag.Bag(world, uid).grid_id(clothes) == 0

    # Worn items are not in the bag, so they cannot be put on again.
    assert await call(s, "hero.addArming", master["hid"], pos, clothes) == {"add_success": False, "gid": 0}
    await call(s, "hero.removeArming", master["hid"], pos)
    with pytest.raises(RpcError):
        await call(s, "hero.addArming", 1, pos, clothes)  # not one of this character's heroes


async def test_hero_exp_levels_up(world: World) -> None:
    s = await _character(world, 30005)
    uid = s.uid or 0
    master = hero.master_row(world, uid)
    table = world.table("EXP_TBL")[int(world.table("CREATURES")[11001][hero.CREATURE_EXP_ID])]
    need = int(table[2]) + int(table[3])
    assert hero.add_exp(world, master, need + 5, master_level=int(master["level"]))
    master = hero.master_row(world, uid)
    assert master["level"] == 3 and master["exp"] == 5
    assert master["curHp"] == hero.max_hp(world, master)


async def test_resource_caps(world: World) -> None:
    """Gains stop at 2,000,000,000 (the client keeps some amounts in a 32-bit int); spending is never capped."""
    from pirate_king_server.modules import user

    s = await _character(world, 7990)
    uid = s.uid or 0
    for column in ("gold_num", "prestige_num", "belly_num", "experience_num"):
        world.database.update("t_user", {column: 1_999_999_000}, [("uid", "=", uid)])
        assert user.add_resource(world, uid, column, 5_000)
        assert user.get_fields(world, uid, [column])[column] == 2_000_000_000
    world.database.update("t_user", {"gold_num": 2_100_000_000}, [("uid", "=", uid)])  # over the cap already
    assert user.add_resource(world, uid, "gold_num", -100)
    assert user.get_fields(world, uid, ["gold_num"])["gold_num"] == 2_099_999_900


async def test_other_players_heroes_show_base_stats(world: World) -> None:
    a = await _character(world, 30091, name="Viewer")
    b = await _character(world, 30092, name="Shown")
    (theirs,) = await call(a, "hero.getRecruitHeroes", b.uid)
    assert theirs["stg"] > 0 and theirs["agile"] > 0 and theirs["itg"] > 0 and theirs["maxHp"] > 0
    assert theirs["stgAdd"] == 0  # no rebirths
    (mine,) = await call(a, "hero.getRecruitHeroes")
    assert "stg" not in mine
