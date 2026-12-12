"""World boss (``modules/boss.py``)."""

from __future__ import annotations

import time
from datetime import datetime

import pytest
from test_gameplay import _character, _pushes
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import boss, switch, user
from pirate_king_server.rpc import Session
from pirate_king_server.world import World

BOSS = 15


def _open_now(world: World, monkeypatch: pytest.MonkeyPatch) -> tuple[int, int]:
    """Boss 15's daily window runs from a minute ago for ten minutes (or the test is skipped near midnight)."""
    now = datetime.now()
    seconds = now.hour * 3600 + now.minute * 60 + now.second
    if not 120 < seconds < 86400 - 1200:
        pytest.skip("too close to midnight")
    row = world.table("BOSS")[BOSS]
    monkeypatch.setitem(row, "activity_end_time", int(time.time()) + 10 * 86400)
    monkeypatch.setitem(row, "activity_day_start_times", {0: seconds - 60})
    monkeypatch.setitem(row, "activity_day_end_times", {0: seconds + 600})
    return boss.window(world, BOSS)


async def _in_scene(world: World, pid: int) -> Session:
    s = await _character(world, pid)
    switch.open_switches(world, s.uid or 0, [boss.SWITCH_ACTIVE])
    await call(s, "city.leaveTown")
    return s


def test_schedule(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    row = world.table("BOSS")[BOSS]  # daily 15:30-15:45
    monkeypatch.setitem(row, "activity_end_time", int(datetime(2030, 12, 31).timestamp()))
    morning = datetime(2026, 5, 1, 10).timestamp()
    start, end = boss.window(world, BOSS, morning)
    assert datetime.fromtimestamp(start) == datetime(2026, 5, 1, 15, 30)
    assert end - start == 900
    assert datetime.fromtimestamp(boss.window(world, BOSS, start + 60)[0]) == datetime(2026, 5, 1, 15, 30)
    assert datetime.fromtimestamp(boss.window(world, BOSS, end + 1)[0]) == datetime(2026, 5, 2, 15, 30)
    assert boss.window(world, BOSS, datetime(2031, 1, 2).timestamp()) == (0, 0)


async def test_attack_and_cooldown(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    start, _end = _open_now(world, monkeypatch)
    s = await _in_scene(world, 9401)
    uid = s.uid or 0
    assert await call(s, "boss.canEnter", BOSS) is True
    info = await call(s, "boss.enterBossCopy", BOSS, 0, 0)
    assert info["hp"] == info["max_hp"] > 0 and info["user_count"] == 1 and info["attack_hp"] == 0
    assert boss.boss(world, BOSS)["start_time"] == start

    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    ret = await call(s, "boss.attack", BOSS)
    assert ret["success"] is True and ret["fight_ret"] and ret["attack_hp"] > 0
    assert ret["attack_list"][0]["uid"] == uid
    assert ret["hp"] == info["max_hp"] - ret["attack_hp"]
    assert ret["belly"] >= belly
    assert await call(s, "boss.attack", BOSS) == []  # 45 s wait

    user.add_resource(world, uid, "gold_num", 100)
    assert await call(s, "boss.subCdTime", BOSS) is True
    assert await call(s, "boss.subCdTime", BOSS) is False  # once per attack
    assert await call(s, "boss.inspireByGold") is True
    assert boss.attack_info(world, BOSS, uid)["inspire"] == 1
    assert (await call(s, "boss.over"))["is_expired"] is True
    assert (await call(s, "boss.getBossBot", BOSS))["set_status"] == 2  # the round runs
    await call(s, "boss.leaveBossCopy")
    assert BOSS not in world.towns


async def test_logoff_in_scene(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    _open_now(world, monkeypatch)
    s = await _in_scene(world, 9404)
    await call(s, "boss.enterBossCopy", BOSS, 0, 0)
    user._logoff(s)
    fields = user.get_fields(world, s.uid or 0, ["last_town_id", "last_place_type", "last_place_data"])
    assert int(fields["last_town_id"]) != BOSS
    assert (fields["last_place_type"], fields["last_place_data"]) == (user.LastPlace.BOSS, BOSS)
    (me,) = await call(s, "user.getUsers")
    assert me["last_place_type"] == user.LastPlace.BOSS  # the boss still runs: back into its scene
    monkeypatch.setitem(world.table("BOSS")[BOSS], "activity_end_time", 1)
    (me,) = await call(s, "user.getUsers")
    assert me["last_place_type"] == user.LastPlace.TOWN


async def test_kill_pays_at_once(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    start, end = _open_now(world, monkeypatch)
    s = await _in_scene(world, 9402)
    uid = s.uid or 0
    await call(s, "boss.enterBossCopy", BOSS, 0, 0)
    level = boss.boss(world, BOSS)["level"]
    world.database.update(boss.BOSS_TABLE, {"hp": 1}, [("boss_id", "=", BOSS)])
    sent = _pushes(s)
    ret = await call(s, "boss.attack", BOSS)
    assert ret["success"] is True and ret["hp"] == 0
    assert ("boss.kill", [BOSS]) in sent
    mails = {m["template_id"] for m in world.database.select("t_mail", ["template_id"], [("reciever_uid", "=", uid)])}
    assert {boss.MAIL_KILL, boss.MAIL_FIRST} <= mails
    result = await call(s, "boss.over")
    assert result["is_killed"] is True and result["order"] == 1 and result["killer_reward"]["belly"] > 0
    assert await call(s, "boss.canEnter", BOSS) is False

    # after the round: no second payout, and the boss is a level up for the next one
    later = boss.boss(world, BOSS, end + boss.BOSS_END_TIME_SHIFT + 1)
    assert later["level"] == level + 1 and later["start_time"] > start
    assert world.database.count("t_mail", [("reciever_uid", "=", uid), ("template_id", "IN", list(range(901, 906)))]) == 2


async def test_round_end_pays_ranking(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    _start, end = _open_now(world, monkeypatch)
    s = await _in_scene(world, 9403)
    uid = s.uid or 0
    await call(s, "boss.enterBossCopy", BOSS, 0, 0)
    await call(s, "boss.attack", BOSS)
    prestige = int(user.get_fields(world, uid, ["prestige_num"])["prestige_num"])
    boss.boss(world, BOSS, end + 1)
    boss.boss(world, BOSS, end + 2)
    assert world.database.count("t_mail", [("reciever_uid", "=", uid), ("template_id", "=", boss.MAIL_FIRST)]) == 1
    assert int(user.get_fields(world, uid, ["prestige_num"])["prestige_num"]) > prestige
    state = boss.boss(world, BOSS, end + boss.BOSS_END_TIME_SHIFT + 1)
    assert state["level"] == 1  # down a level, kept at the minimum


async def test_bot(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    start, end = _open_now(world, monkeypatch)
    s = await _in_scene(world, 9405)
    uid = s.uid or 0
    world.database.update(user.TABLE, {"vip": 10}, [("uid", "=", uid)])
    monkeypatch.setitem(world.table("VIP")[10], "boss_atk_gold", 1)
    assert (await call(s, "boss.getBossBot", BOSS))["set_status"] == 2  # the round runs
    assert await call(s, "boss.setBossBot", BOSS, 1) is False
    # set as in the setting time: the row's last attack is the round's start, as rpcfw
    boss.attack_info(world, BOSS, uid)
    boss._save(world, BOSS, uid, flags=boss.FLAGS_BOT | boss.FLAGS_BOT_SUB_CD_TIME, last_attack_time=start)
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    boss.boss(world, BOSS, end + 1)
    mails = world.database.select("t_mail", ["template_id"], [("reciever_uid", "=", uid)])
    assert boss.MAIL_BOT_SUB_TIME in {int(m["template_id"]) for m in mails}
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) < gold


def test_setting_status(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    row = world.table("BOSS")[BOSS]  # daily 15:30-15:45
    monkeypatch.setitem(row, "activity_end_time", int(datetime(2030, 12, 31).timestamp()))
    day = datetime(2026, 5, 2)
    assert boss.before_end(world, BOSS, day.replace(hour=10).timestamp()) == datetime(2026, 5, 1, 15, 45).timestamp()
    assert boss._setting_status(world, BOSS, int(day.replace(hour=10).timestamp())) == 1
    assert boss._setting_status(world, BOSS, int(day.replace(hour=15, minute=28).timestamp())) == 2
    assert boss._setting_status(world, BOSS, int(day.replace(hour=16).timestamp())) == 3
