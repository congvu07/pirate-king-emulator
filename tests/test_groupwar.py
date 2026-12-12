"""Camp war (``modules/groupwar.py``)."""

from __future__ import annotations

import asyncio
import time

import pytest
from test_gameplay import _character, _pushes
from test_harbor_bots import _set_level
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import groupwar, harbor_bots, honourshop, user
from pirate_king_server.world import World


def test_schedule(world: World) -> None:
    battles = groupwar.battle_list(world)
    assert sorted(battles) == list(range(1, 15))
    first, second = battles[1], battles[2]
    assert (first["attacker"], first["defender"], second["attacker"]) == (1, 2, 2)
    assert first["endTime"] - first["startTime"] == 900
    assert second["startTime"] == first["endTime"] + 300
    assert time.localtime(first["startTime"])[3:6] == (19, 45, 0) and time.localtime(first["startTime"]).tm_wday == 0
    assert groupwar._match_level([(1, 2), (9, 3), (9999, 6)], 5) == 3
    assert groupwar._match_level([(1, 2), (9, 3), (9999, 6)], 1) == 2


async def test_a_round(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 9801, name="Smoker")
    uid = s.uid or 0
    _set_level(world, uid, 45)
    today = groupwar.current_battle(world, groupwar.battle_list(world)[1]["startTime"] + 1)
    weekday = time.localtime().tm_wday + 1
    plan = groupwar.battle_list(world)[weekday * 2 - 1]
    clock = {"now": float(plan["startTime"] - 100)}
    monkeypatch.setattr(groupwar.time, "time", lambda: clock["now"])
    assert today is not None
    assert await call(s, "groupwar.enter") == {"ret": "fail"}  # before the battle

    clock["now"] = plan["startTime"] + 1.0
    entered = await call(s, "groupwar.enter")
    assert entered == {"ret": "ok", "res": plan["id"]}
    found = groupwar.running(world, plan["id"])
    assert found is not None and len(found.bots) == groupwar.BOTS_PER_SIDE * 2
    assert all(harbor_bots.is_bot(world, b) for b in found.bots)
    info = await call(s, "groupwar.getEnterInfo", plan["id"])
    res = info["res"]
    assert res["attacker"]["groupId"] == 1 and res["field"]["roadLength"] == 17000
    assert res["user"]["groupId"] in (1, 2) and res["user"]["extra"]["info"]["isFirst"] == 1
    mine = int(res["user"]["groupId"])
    portal = 2 if mine == found.attacker else 2 + groupwar.ROAD_NUM
    assert (await call(s, "groupwar.join", plan["id"], portal))["ret"] == "waitTime"  # still preparing

    clock["now"] = found.prepare_end + 1.0
    joined = await call(s, "groupwar.join", plan["id"], portal)
    assert joined["ret"] == "ok" and joined["reward"] == {"score": 3, "honour": 1}
    assert (await call(s, "groupwar.join", plan["id"], portal))["ret"] == "battling"
    assert honourshop.load(world, uid)["honour_point"] == 1

    sent = _pushes(s)
    while uid in found.units or found.waiting(uid):
        clock["now"] += 1
        groupwar.tick(world, found, clock["now"])
        await asyncio.sleep(0)  # pushes from a tick go out as tasks
        assert clock["now"] < found.end
    names = {name for name, _ in sent}
    assert groupwar.PUSH_REFRESH in names
    assert names & {groupwar.PUSH_TOUCH_DOWN, groupwar.PUSH_FIGHT_WIN, groupwar.PUSH_FIGHT_LOSE}
    refresh = next(p for n, p in sent if n == groupwar.PUSH_REFRESH)
    assert set(refresh["field"]) >= {"road", "transfer", "roadState", "touchdown", "leave"}
    assert len(refresh["field"]["transfer"]) == groupwar.ROAD_NUM * 2

    # Bots play on their own: within the half, the field sees fights and touchdowns.
    for _ in range(120):
        clock["now"] += 1
        groupwar.tick(world, found, clock["now"])
    assert sum(found.resources.values()) == 2 * int(groupwar._conf(world)["initResource"])
    assert groupwar.score_top(world)

    # The first half ends: the result goes to the player.
    clock["now"] = found.end + 1.0
    groupwar.tick(world, found, clock["now"])
    await asyncio.sleep(0)
    assert found.over and any(n == groupwar.PUSH_RECKON for n, _ in sent)

    # Second half: its end mails the round's rewards (rank by score) to the player only.
    second = groupwar.create_battle(world, plan["id"] + 1, plan["endTime"] + 301)
    assert second is not None
    honour = honourshop.load(world, uid)["honour_point"]
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    groupwar.battle_end(world, second)
    mails = world.database.select("t_mail", ["reciever_uid"], [("template_id", "=", groupwar.MAIL_REWARD)])
    assert [int(m["reciever_uid"]) for m in mails] == [uid]
    assert honourshop.load(world, uid)["honour_point"] > honour
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) > belly


async def test_inspire_and_join_cd(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 9802, name="Tashigi")
    uid = s.uid or 0
    _set_level(world, uid, 45)
    weekday = time.localtime().tm_wday + 1
    plan = groupwar.battle_list(world)[weekday * 2]
    clock = {"now": float(plan["startTime"] + 40)}
    monkeypatch.setattr(groupwar.time, "time", lambda: clock["now"])
    assert (await call(s, "groupwar.enter"))["ret"] == "ok"
    ret = await call(s, "groupwar.inspire", 0)
    assert ret["ret"] in ("ok", "no_inspire") and ret["res"]["cost"] == 45 * 10
    assert (await call(s, "groupwar.inspire", 0))["ret"] == "cdtime"
    assert (await call(s, "groupwar.inspire", 1))["ret"] in ("ok", "no_inspire")  # gold has no cooldown
    s.values[groupwar.SESSION_LEAVE_BATTLE_TIME] = int(clock["now"])
    assert (await call(s, "groupwar.join", plan["id"], 1))["ret"] == "cdtime"
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    assert await call(s, "groupwar.removeJoinCd") == {"ret": "ok", "res": 10}
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - 10
    assert (await call(s, "groupwar.removeJoinCd"))["res"] == 0  # no cooldown left
    assert await call(s, "groupwar.leave", plan["id"]) is True
    info = await call(s, "groupwar.groupBattleInfo")
    assert len(info["battleList"]) == 14 and set(info["groupList"]) == {1, 2}
