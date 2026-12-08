"""The arena (``modules/arena.py``) and its quest, 1019."""

from __future__ import annotations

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
