"""Team battle with robot teammates (copy group armies)."""

from __future__ import annotations

from typing import Any

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import battle, copy, group_battle
from pirate_king_server.world import World

ARMY = 100001  # copy 3, 2 to 3 members, after army 221


async def _ready(world: World) -> tuple[Any, int, int]:
    s = await _character(world, 8201, name="Robin")
    robot = await _character(world, 8202, name="Franky")
    uid, robot_uid = s.uid or 0, robot.uid or 0
    copies = copy.Copies(world, uid)
    copies.add(3)
    copies.copies[3]["va_copy_info"]["defeat_id_times"][221] = 1
    copies.save(3)
    return s, uid, robot_uid


async def test_robot_team_battle(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s, uid, robot_uid = await _ready(world)
    assert await call(s, "copy.getCommonGroupArmyDefeatNum") == 10
    assert await call(s, "team.enter", ARMY) == []
    # robots must be friends
    invite = {robot_uid: {"uid": robot_uid, "utid": 2, "uname": "Franky"}}
    assert await call(s, "copy.saveCommonGroupBattleInviteSetting", invite) == "err"
    await call(s, "friend.addFriend", robot_uid)
    assert await call(s, "copy.saveCommonGroupBattleInviteSetting", invite) == "ok"
    assert list(await call(s, "copy.getCommonGroupBattleInviteSetting")) == [robot_uid]

    # a real fight runs (and these two level-1 characters lose)
    lost = await call(s, "copy.startCommonGroupBattleAutoAttack", [uid, robot_uid], ARMY)
    assert lost["server"]["result"] is False and lost["client"] and lost["reward"]["exp"] == 0
    assert await call(s, "copy.getCommonGroupArmyDefeatNum") == 10

    # a won fight: one attack spent, the army counted, the rewards paid
    real = battle.do_multi_hero

    def won(*args: Any, **kwargs: Any) -> dict[str, Any]:
        result = real(*args, **kwargs)
        result["server"]["result"] = True
        return result

    monkeypatch.setattr(battle, "do_multi_hero", won)
    world.database.update("t_user", {"fight_cdtime": 0}, [("uid", "=", uid)])
    belly = world.database.select_one("t_user", ["belly_num", "experience_num"], [("uid", "=", uid)])
    result = await call(s, "copy.startCommonGroupBattleAutoAttack", [uid, robot_uid], ARMY)
    army = world.table("GROUP_ARMY")[ARMY]
    reward = result["reward"]
    assert reward["exp"] == int(army["init_exp"] * (1 + int(army["captain_exp"]) / 1000))  # the leader's bonus
    assert reward["experience"] == int(army["init_experience"] * (1 + int(army["captain_experience"]) / 1000))
    after = world.database.select_one("t_user", ["belly_num", "experience_num"], [("uid", "=", uid)])
    assert after["experience_num"] == belly["experience_num"] + reward["experience"]
    assert await call(s, "copy.getCommonGroupArmyDefeatNum") == 9
    assert copy.Copies(world, uid).get(3)["va_copy_info"]["defeat_id_times"][ARMY] == 1


async def test_team_size_and_leader(world: World) -> None:
    s, uid, robot_uid = await _ready(world)
    from pirate_king_server.rpc import RpcError

    with pytest.raises(RpcError):  # the army needs 2 to 3 members
        await call(s, "copy.startCommonGroupBattleAutoAttack", [uid], ARMY)
    with pytest.raises(RpcError):  # the player leads
        await call(s, "copy.startCommonGroupBattleAutoAttack", [robot_uid, uid], ARMY)
    assert group_battle._experience_addition(world, ARMY) == 1.0  # a normal army has no time bonus
