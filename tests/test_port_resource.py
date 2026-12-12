"""Harbour resource points (``modules/port.py``): taking, digging, plundering, extending and giving up."""

from __future__ import annotations

import time
from typing import Any

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import battle, mail, port, switch, user
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World

PORT = 8


async def _ready(world: World, pid: int, name: str) -> Session:
    s = await _character(world, pid, name=name)
    uid = s.uid or 0
    switch.open_switches(world, uid, [port.SWITCH_PORT_RESOURCE])
    port.move_into_port(world, uid, PORT)
    world.database.update(user.TABLE, {"belly_num": 0, "fight_cdtime": 0, "prestige_num": 0},
                          [("uid", "=", uid)])
    return s


def _point(world: World, index: int = 0) -> tuple[int, int]:
    groups = world.table("PORT")[PORT]["port_resource_groups"]
    page = int(next(iter(groups)))
    resources = list(world.table("PORTRESOURCE")[int(groups[page])]["port_resource_list"])
    return page, int(resources[index])


def _fake_fights(monkeypatch: pytest.MonkeyPatch, appraisals: list[str]) -> None:
    def do_hero(world: World, f1: Any, f2: Any, *_: Any) -> dict[str, Any]:
        return {"server": {"appraisal": appraisals.pop(0), "brid": 7, "team1": [], "team2": []}, "client": "rec"}

    monkeypatch.setattr(battle, "do_hero", do_hero)


def _belly(world: World, uid: int) -> int:
    return int(user.get_fields(world, uid, ["belly_num"])["belly_num"])


def _mails(world: World, uid: int) -> list[int]:
    return [int(r["template_id"]) for r in world.database.select(mail.TABLE, ["template_id"],
                                                                  [("reciever_uid", "=", uid)])]


async def test_closed_until_the_switch(world: World) -> None:
    s = await _character(world, 9301)
    page, res = _point(world)
    with pytest.raises(RpcError):
        await call(s, "port.attackResource", PORT, page, res)


async def test_take_dig_extend_and_give_up(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 9302, "Zoro")
    uid = s.uid or 0
    page, res = _point(world)
    _fake_fights(monkeypatch, ["F", "S"])
    lost = await call(s, "port.attackResource", PORT, page, res)
    assert lost["error_code"] == port.ERROR_OK and lost["fight_ret"] == "rec"
    assert (await call(s, "port.resourceInfo", PORT, page))[res] == []
    assert port.MAIL_ATTACK_DEFAULT_FAILED in _mails(world, uid)
    world.database.update(user.TABLE, {"fight_cdtime": 0}, [("uid", "=", uid)])
    won = await call(s, "port.attackResource", PORT, page, res)
    assert won["error_code"] == port.ERROR_OK
    info = (await call(s, "port.resourceInfo", PORT, page))[res]
    assert info["uid"] == uid and info["is_excavate"] == 0
    assert [r["resource_id"] for r in await call(s, "port.selfResourceInfo")] == [res]

    # One point below 50,000 prestige.
    world.database.update(user.TABLE, {"fight_cdtime": 0}, [("uid", "=", uid)])
    assert (await call(s, "port.attackResource", PORT, page, _point(world, 1)[1]))["error_code"] == \
        port.ERROR_MAX_GOLD_MINE
    world.database.update(user.TABLE, {"prestige_num": 50000}, [("uid", "=", uid)])
    protected = int(port.resource_config(world, PORT, page, res)["port_resource_protected_time"]) > 0
    if protected:  # a point just taken cannot be attacked for a while
        assert (await call(s, "port.attackResource", PORT, page, res))["error_code"] ==             port.ERROR_IN_PROTECTED_TIME
    guard = int(port.resource_config(world, PORT, page, res)["port_resource_protected_time"])
    world.database.update(port.RESOURCE_TABLE, {"occupy_time": int(time.time()) - guard - 1},
                          [("port_id", "=", PORT), ("resource_id", "=", res)])
    with pytest.raises(RpcError):  # one's own point
        await call(s, "port.attackResource", PORT, page, res)

    # Digging: within the day's hours and the first minutes of holding, once.
    now = int(time.time())
    world.database.update(port.RESOURCE_TABLE, {"occupy_time": now - 5},
                          [("port_id", "=", PORT), ("resource_id", "=", res)])
    monkeypatch.setattr(port, "_today_at", lambda clock, t: now - 10 if str(clock) == "100000" else now + 10)
    assert await call(s, "port.excavateResource", PORT, page, res) is True
    assert await call(s, "port.excavateResource", PORT, page, res) is False

    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    assert await call(s, "port.extendResourceTimeByGold", PORT, page, res, 1) == 1
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - 3
    assert await call(s, "port.extendResourceTimeByGold", PORT, page, res, 1) == -6
    info = (await call(s, "port.resourceInfo", PORT, page))[res]
    config = port.resource_config(world, PORT, page, res)
    assert info["due_time"] == info["occpuy_time"] + int(config["port_resource_time"]) + 7200

    world.database.update(port.RESOURCE_TABLE, {"occupy_time": now - 1000},
                          [("port_id", "=", PORT), ("resource_id", "=", res)])
    got = await call(s, "port.givenupResource", PORT, page, res)
    assert got["giveup_success"] is True and got["belly"] > 0 and port.MAIL_DUE in _mails(world, uid)
    assert (await call(s, "port.resourceInfo", PORT, page))[res] == []


async def test_overdue_points_are_released(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 9303, "Sanji")
    uid = s.uid or 0
    page, res = _point(world)
    _fake_fights(monkeypatch, ["S"])
    await call(s, "port.attackResource", PORT, page, res)
    config = port.resource_config(world, PORT, page, res)
    world.database.update(port.RESOURCE_TABLE, {"occupy_time": int(time.time()) - int(config["port_resource_time"])},
                          [("port_id", "=", PORT), ("resource_id", "=", res)])
    assert (await call(s, "port.resourceInfo", PORT, page))[res] == []
    level = max(min(user.master_level(world, uid), int(world.table("PORT")[PORT]["port_resource_user_level_up"])),
                int(world.table("PORT")[PORT]["port_resource_user_level_low"]))
    expected = round(int(config["port_resource_output"]) * int(config["port_resource_time"]) * level * 0.0002)
    assert abs(_belly(world, uid) - expected) <= 1


async def test_plunder_and_take_over(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    holder = await _ready(world, 9304, "Robin")
    thief = await _ready(world, 9305, "Franky")
    h_uid, t_uid = holder.uid or 0, thief.uid or 0
    page, res = _point(world)
    _fake_fights(monkeypatch, ["S", "S"])
    await call(holder, "port.attackResource", PORT, page, res)
    assert await call(thief, "port.plunderResource", PORT, page, res) == []  # not dug yet
    world.database.update(port.RESOURCE_TABLE, {"is_excavate": 1}, [("port_id", "=", PORT), ("resource_id", "=", res)])

    monkeypatch.setattr(port, "_roll", lambda: port.MODULUS)  # no fight
    got = await call(thief, "port.plunderResource", PORT, page, res)
    assert got["plunder_success"] is True and got["is_battle"] is False and got["belly"] > 0
    assert port.MAIL_EXPLOIT_NOBATTLE_ATTACK in _mails(world, t_uid)
    assert port.MAIL_EXPLOIT_NOBATTLE_DEFEND in _mails(world, h_uid)
    info = (await call(thief, "port.resourceInfo", PORT, page))[res]
    assert info["plunder_time"] == 1 and info["plunder_protect_time"] > time.time()
    assert port.berth(world, t_uid)["plunder_time"] == 1
    assert await call(thief, "port.plunderResource", PORT, page, res) == []  # protected for a while

    # Taking it over (after its protection) pays the old holder what was gathered.
    protected = int(port.resource_config(world, PORT, page, res)["port_resource_protected_time"])
    world.database.update(port.RESOURCE_TABLE, {"occupy_time": int(time.time()) - protected - 1},
                          [("port_id", "=", PORT), ("resource_id", "=", res)])
    before = _belly(world, h_uid)
    taken = await call(thief, "port.attackResource", PORT, page, res)
    assert taken["error_code"] == port.ERROR_OK
    assert (await call(thief, "port.resourceInfo", PORT, page))[res]["uid"] == t_uid
    assert _belly(world, h_uid) >= before + 1 and port.MAIL_DEFEND_FAILED in _mails(world, h_uid)


async def test_real_fight(world: World) -> None:
    s = await _ready(world, 9306, "Brook")
    page, res = _point(world)
    got = await call(s, "port.attackResource", PORT, page, res)
    assert got["error_code"] == port.ERROR_OK and got["appraisal"] in battle.APPRAISAL and got["fight_ret"]
