"""The arena (``modules/arena.py``) and its quest, 1019."""

from __future__ import annotations

import time

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import arena, switch, task, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_arena(world: World) -> None:
    s = await _character(world, 8101)
    uid = s.uid or 0
    world.database.update("t_user", {"vip": 0}, [("uid", "=", uid)])
    with pytest.raises(RpcError):
        await call(s, "arena.getInfo")  # switch 19 not open
    switch.open_switches(world, uid, [arena.SWITCH_ARENA])

    entered = await call(s, "arena.enterArena")
    res = entered["res"]
    assert entered["ret"] == "ok" and res["position"] == 6  # after the five arena guards
    assert len(res["opponents"]) == 5 and {o["position"] for o in res["opponents"]} == {1, 2, 3, 4, 5}
    assert res["challenge_num"] == 0 and res["arena_msg"] == [] and res["reward_time"] > 0

    before = user.get_fields(world, uid, ["prestige_num", "experience_num"])
    target = res["opponents"][-1]
    result = await call(s, "arena.challenge", target["position"], target["uid"])
    assert result["ret"] == "ok" and result["atk"]["fightRet"]
    level = user.master_level(world, uid)
    assert result["prestige_num"] == before["prestige_num"] + arena.REWARD_PRESTIGE
    assert result["experience_num"] == before["experience_num"] + arena.REWARD_EXPERIENCE * level
    info = (await call(s, "arena.getInfo"))["res"]
    assert info["challenge_num"] == 1
    if result["arena_msg"]["attack_res"]:  # a win takes the defender's place
        assert info["position"] == target["position"]
        assert arena._get(world, int(target["uid"]))["position"] == 6  # type: ignore[index]
    else:
        assert info["position"] == 6 and info["fight_cdtime"] > 0
        assert (await call(s, "arena.clearCdtime"))["cost"] > 0
    assert (await call(s, "arena.enterArena"))["res"]["arena_msg"][0]["attack_uid"] == uid
    positions = await call(s, "arena.getPositionList")
    assert [p["position"] for p in positions] == [1, 2, 3, 4, 5, 6]
    assert await call(s, "arena.challenge", 99) == {"ret": "position_err", "atk": {}, "cost": 0, "opponents": []}


async def test_arena_quest(world: World) -> None:
    """Quest 1019 follows 11010, opens the arena when accepted and is done by one challenge."""
    s = await _character(world, 8102)
    uid = s.uid or 0
    world.database.insert(task.TABLE, {"kid": 987600, "taskId": 11010, "uid": uid, "complete_time": 1,
                                       "status": task.Status.COMPLETE, "va_task": []})
    world.database.update("t_hero", {"level": 14}, [("uid", "=", uid)])
    assert 1019 in {q["taskId"] for q in (await call(s, "task.getAllTask"))["canAccept"]}
    assert (await call(s, "task.accept", 1019))["ret"] == "ok"
    assert switch.is_open(world, uid, arena.SWITCH_ARENA)
    res = (await call(s, "arena.enterArena"))["res"]
    target = res["opponents"][0]
    await call(s, "arena.challenge", target["position"], target["uid"])
    assert (await call(s, "task.complete", 1019))["ret"] == "ok"
    assert 1037 in {q["taskId"] for q in (await call(s, "task.getAllTask"))["canAccept"]}


async def test_reward_round(world: World) -> None:
    from pirate_king_server.modules import mail

    s = await _character(world, 8109)
    uid = s.uid or 0
    switch.open_switches(world, uid, [arena.SWITCH_ARENA])
    await call(s, "arena.enterArena")
    position = int(world.database.select_one("t_arena", ["position"], [("uid", "=", uid)])["position"])
    end = arena.reward_time() - 2 * arena.REWARD_LAST_DAYS * 86400  # login already paid the last round
    arena.run_due(world, end + 60)
    arena.run_due(world, end + 120)  # once a round
    row = world.database.select_one("t_arena", ["va_reward", "reward_time"], [("uid", "=", uid)])
    prize = world.table("ARENA_REWARD")[position]
    rate = arena.active_rate(end + 60)
    assert row["va_reward"]["belly"] == int(prize["belly"]) * rate and row["va_reward"]["position"] == position
    mails = world.database.select(mail.TABLE, ["template_id"], [("reciever_uid", "=", uid)])
    assert [m["template_id"] for m in mails].count(arena.MAIL_ARENA_AWARD) == 1
    world.database.update("t_arena", {"reward_time": int(time.time())}, [("uid", "=", uid)])
    assert await call(s, "arena.hasReward") == 1
    got = await call(s, "arena.getPositionReward")
    assert got["ret"] == "ok" and got["res"]["position"] == position


async def test_lucky_positions(world: World) -> None:
    from pirate_king_server.modules import mail

    s = await _character(world, 8110)
    uid = s.uid or 0
    switch.open_switches(world, uid, [arena.SWITCH_ARENA])
    await call(s, "arena.enterArena")
    position = int(world.database.select_one("t_arena", ["position"], [("uid", "=", uid)])["position"])
    end = arena.reward_time() - 3 * arena.REWARD_LAST_DAYS * 86400
    arena.generate_lucky(world, end - arena.REWARD_LAST_DAYS * 86400)  # this round's places
    row = world.database.select_one(arena.LUCKY_TABLE, ["va_lucky"], [("begin_date", "=", arena._date(end))])
    assert row is not None and len(row["va_lucky"]) == len(arena.LUCKY_POSITIONS)
    assert len({e["position"] for e in row["va_lucky"]}) == len(arena.LUCKY_POSITIONS)
    row["va_lucky"][-1]["position"] = position  # make the character lucky
    world.database.update(arena.LUCKY_TABLE, {"va_lucky": row["va_lucky"]}, [("begin_date", "=", arena._date(end))])
    arena.run_due(world, end + 60)
    mails = world.database.select(mail.TABLE, ["template_id"], [("reciever_uid", "=", uid)])
    assert arena.MAIL_ARENA_LUCKY_AWARD in [m["template_id"] for m in mails]
    world.database.conn.execute(f"DELETE FROM {arena.LUCKY_TABLE} WHERE begin_date > ?",  # the login's later rounds
                                (arena._date(end + arena.REWARD_LAST_DAYS * 86400),))
    lists = await call(s, "arena.getRewardLuckyList")
    winner = next(e for e in lists["last"] if e.get("uid") == uid)
    assert winner["position"] == position and winner["gold"] == 50 and "master_htid" in winner
    assert len(lists["current"]) == len(arena.LUCKY_POSITIONS) and "uid" not in lists["current"][0]


def test_upgrade_broadcast() -> None:
    assert arena.upgrade_broadcast(150, 250) == 200
    assert arena.upgrade_broadcast(250, 450) == -1
    assert arena.upgrade_broadcast(100, 1200) == 1000
