"""The abyss copies (``modules/abysscopy.py``)."""

from __future__ import annotations

from typing import Any

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import abysscopy, copy, switch, user
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.rpc.core import Request
from pirate_king_server.world import World

COPY_ID = 400001


async def _explorer(world: World, pid: int, name: str, monkeypatch: pytest.MonkeyPatch) -> Session:
    s = await _character(world, pid, name=name)
    switch.open_switches(world, s.uid or 0, [abysscopy.SWITCH_ABYSS_COPY])
    monkeypatch.setattr(copy, "is_enemy_defeated", lambda *a: 1)  # the copies' armies of the main copies
    return s


def test_team_execute_prefix() -> None:
    request = Request.from_payload({"method": "team.excute.abysscopy.enterRoom", "args": [1, 2, 3],
                                    "callback": {"callbackName": "re.x"}})
    assert request.method == "abysscopy.enterRoom"


def test_weeks() -> None:
    assert abysscopy.weeks_between(1_700_000_000, 1_700_000_000 + 7 * 86400, abysscopy.WEEK_OFFSET) == 1
    assert abysscopy.match_level({0: {0: 50, 1: 5}, 1: {0: 100, 1: 10}}, 75) == 5
    assert abysscopy.match_level({0: {0: 50, 1: 5}}, 10, 7) == 7


async def test_run(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _explorer(world, 9901, "Diver", monkeypatch)
    uid = s.uid or 0
    info = await call(s, "abysscopy.getUserInfo")
    week = world.table("ABYSS_USER")["baseChallengeNum"]
    assert info["copyList"][COPY_ID] == abysscopy.COPY_OPEN_ENTER and info["weekClgNum"] == week
    assert (await call(s, "abysscopy.buyChallengeNum", 1))["curClgNum"] == week + 1
    assert await call(s, "team.enter", COPY_ID) == []
    assert await call(s, "abysscopy.create", COPY_ID, False, 0) == "ok"
    assert len(await call(s, "team.enter", COPY_ID)) == 1
    assert await call(s, "team.start") == "ok"
    me = (await call(s, "abysscopy.getAllUser"))[uid]
    assert me["captain"] and me["fightNum"] == world.table("ABYSS_COPY")[COPY_ID]["baseFightNumArr"][1]

    monkeypatch.setattr(abysscopy, "_battle", lambda *a: (True, "replay", 1))
    run = abysscopy._run(s)
    first = next(r for r, room in run.data["rooms"].items() if isinstance(room, dict))
    room = await call(s, "abysscopy.enterRoom", first, 100, 100)
    assert room["townId"] >= 1_000_000
    for _ in range(60):
        if run.passed():
            break
        target = next(((r, a) for r, rm in run.data["rooms"].items() if isinstance(rm, dict)
                       for a, e in rm["enemyAnchors"].items() if e["state"] == abysscopy.ENEMY_CAN_ATK), None)
        assert target is not None, "nothing left to attack"
        await call(s, "abysscopy.enterRoom", target[0], 100, 100)
        run.data["userList"][uid]["fightNum"] = 99  # enough fights for the whole copy
        assert (await call(s, "abysscopy.onArmy", target[1]))["ret"] == "ok"
    assert run.passed()
    rec = abysscopy.load(world, uid)
    assert COPY_ID in rec["va_abyss"]["passed"] and rec["left_clg_num"] == week  # one used
    with pytest.raises(RpcError):
        await call(s, "abysscopy.onArmy", 1)  # passed

    cards: dict[int, Any] = (await call(s, "abysscopy.dealCard"))[uid]
    assert len(cards) == abysscopy.CARD_NUM
    with pytest.raises(RpcError):
        await call(s, "abysscopy.dealCard")  # once
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    assert (await call(s, "abysscopy.flopCard", 3))["gold"] == 0
    assert (await call(s, "abysscopy.flopCard", 1))["gold"] == world.table("ABYSS_USER")["cardCostGoldArr"][0]
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) < gold
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    await call(s, "abysscopy.rewardCard", 3)
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) >= belly
    with pytest.raises(RpcError):
        await call(s, "abysscopy.rewardCard", 1)  # one card only
    await call(s, "abysscopy.leave")
    assert abysscopy.load(world, uid)["cur_copy_uuid"] == 0 and run.data["uuid"] not in abysscopy._runs


async def test_real_fight_and_trigger(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _explorer(world, 9902, "Fighter", monkeypatch)
    await call(s, "abysscopy.create", COPY_ID, False, 0)
    await call(s, "team.start")
    run = abysscopy._run(s)
    first = next(r for r, room in run.data["rooms"].items() if isinstance(room, dict))
    await call(s, "abysscopy.enterRoom", first, 100, 100)
    anchor = next(a for a, e in run.room(first)["enemyAnchors"].items() if e["state"] == abysscopy.ENEMY_CAN_ATK)
    ret = await call(s, "abysscopy.onArmy", anchor)
    assert ret["ret"] == "ok" and ret["btStr"]
    left = run.user(s.uid or 0)
    assert left["fightNum"] < world.table("ABYSS_COPY")[COPY_ID]["baseFightNumArr"][1]
