"""Treasure hunt (``modules/treasure.py``)."""

from __future__ import annotations

import time
from typing import Any

import pytest
from test_gameplay import _character, _pushes
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import battle, elves, switch, treasure, user
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World


async def _ready(world: World, pid: int, name: str = "Luffy") -> Session:
    s = await _character(world, pid, name=name)
    switch.open_switches(world, s.uid or 0, [treasure.SWITCH_TREASURE])
    return s


def _always(monkeypatch: pytest.MonkeyPatch, opens: bool) -> None:
    monkeypatch.setattr(treasure, "_roll", lambda: 1 if opens else treasure.RATE_BASE)


def _fake_fights(monkeypatch: pytest.MonkeyPatch, appraisals: list[str]) -> None:
    def do_hero(world: World, f1: Any, f2: Any, round_type: int, callback: Any = None, *_: Any) -> dict[str, Any]:
        server = {"appraisal": appraisals.pop(0), "brid": 7}
        if callback is not None:
            callback(server)
        return {"server": server, "client": "record"}

    monkeypatch.setattr(battle, "do_hero", do_hero)


def _fields(world: World, uid: int, *names: str) -> list[int]:
    row = user.get_fields(world, uid, list(names))
    return [int(row[n]) for n in names]


async def test_closed_until_the_switch(world: World) -> None:
    s = await _character(world, 8701)
    with pytest.raises(RpcError):
        await call(s, "treasure.getInfo")


async def test_refresh_hunt_and_land(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 8702)
    uid = s.uid or 0
    info = await call(s, "treasure.getInfo")
    assert info["hunt_aviable_num"] == 5 and info["is_return"] == 0
    assert info["line"] == {1: {"cur_pos": 0}, 2: {"cur_pos": 0}}

    _always(monkeypatch, True)
    assert await call(s, "treasure.refresh", 2) == {"ret": "ok", "openNext": 1}
    info = await call(s, "treasure.getInfo")
    assert info["line"] == {1: {"cur_pos": -1}, 2: {"cur_pos": 1}} and info["experience_refresh_num"] == 1
    with pytest.raises(RpcError):  # the other line is locked
        await call(s, "treasure.hunt", 1, 0)

    _always(monkeypatch, False)
    for _ in range(7):
        await call(s, "treasure.refresh", 2)
    gold = _fields(world, uid, "gold_num")[0]
    assert (await call(s, "treasure.refresh", 2))["openNext"] == 0  # the 9th try costs VIP gold
    assert _fields(world, uid, "gold_num")[0] == gold - 10

    assert await call(s, "treasure.hunt", 2, 1) == "ok"
    info = await call(s, "treasure.getInfo")
    assert info["is_return"] == 1 and info["using_map_id"] == 102 and info["hunt_aviable_num"] == 4
    scene = await call(s, "treasure.enterReturnScene")
    assert [r["uid"] for r in scene] == [uid] and scene[0]["using_map_id"] == 102
    with pytest.raises(RpcError):
        await call(s, "treasure.refresh", 2)

    # The trip is over: it lands when next read, paying the map.
    belly, prestige = _fields(world, uid, "belly_num", "prestige_num")
    world.database.update(treasure.TABLE, {"return_end_time": int(time.time()) - 1}, [("uid", "=", uid)])
    sent = _pushes(s)
    info = await call(s, "treasure.getInfo")
    assert info["is_return"] == 0 and info["using_map_id"] == 0
    assert info["line"] == {1: {"cur_pos": 0}, 2: {"cur_pos": 0}}
    config = world.table("TREASURE")[102]
    assert _fields(world, uid, "belly_num", "prestige_num") == [belly + int(config["reward_belly"]),
                                                                prestige + int(config["reward_prestige"])]
    names = [n for n, _ in sent]
    assert "re.mail.newMail" in names, names
    assert "treasureArrived" in names, names


async def test_return_by_gold_and_stars(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 8703)
    uid = s.uid or 0
    _always(monkeypatch, True)
    for _ in range(4):
        await call(s, "treasure.refresh", 1)
    await call(s, "treasure.hunt", 1, 4)
    map_id = world.table("TREASURE_LEVEL")[1]["line"][1][4]
    stars = world.table("SCORE_EXCHANGE")["treasure_score"][int(world.table("TREASURE")[map_id]["quality"])]
    gold = _fields(world, uid, "gold_num")[0]
    got = await call(s, "treasure.huntReturnByGold")
    assert got["ret"] == "ok" and got["gold"] == 20  # 20 minutes, 1 gold a minute
    assert _fields(world, uid, "gold_num")[0] == gold - 20
    info = await call(s, "treasure.getInfo")
    assert info["red_score"] == int(stars["red_score"]) and info["purple_score"] == int(stars["purple_score"])
    assert (await call(s, "treasure.huntReturnByGold"))["ret"] == "returned"

    template_id, config = next((t, c) for t, c in world.table("SCORE_EXCHANGE")["treasure_exchange"].items()
                               if c["type"] == "red")
    with pytest.raises(RpcError):
        await call(s, "treasure.exchangeItemWithScore", template_id)
    va = treasure._raw(world, uid)["va_treasure"]  # type: ignore[index]
    va["red_score"] = int(config["score"])
    world.database.update(treasure.TABLE, {"va_treasure": va}, [("uid", "=", uid)])
    assert (await call(s, "treasure.exchangeItemWithScore", template_id))["ret"] == "ok"
    assert (await call(s, "treasure.getInfo"))["red_score"] == 0


async def test_rob(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    sailor, robber = await _ready(world, 8704), await _ready(world, 8705, "Zoro")
    sailor_uid, robber_uid = sailor.uid or 0, robber.uid or 0
    assert (await call(robber, "treasure.rob", sailor_uid))["ret"] == "nothing"
    await call(sailor, "treasure.hunt", 2, 0)  # map 101
    _fake_fights(monkeypatch, ["A", "F", "A", "A"])
    belly = _fields(world, robber_uid, "belly_num")[0]
    got = await call(robber, "treasure.rob", sailor_uid)
    config = world.table("TREASURE")[101]
    assert got["res"] == 1 and got["mapId"] == 101 and got["fightRet"] == "record"
    assert got["belly"] == int(config["reward_belly"]) // 10  # same level: 10 %
    assert _fields(world, robber_uid, "belly_num")[0] == belly + got["belly"]
    sailor_info = treasure.load(world, sailor_uid)
    assert sailor_info["be_robbed_num"] == 1 and sailor_info["sub_profit"] == 10
    assert (await call(robber, "treasure.rob", sailor_uid))["res"] == 0  # lost: no count
    await call(robber, "treasure.rob", sailor_uid)
    assert (await call(robber, "treasure.rob", sailor_uid))["ret"] == "max"  # robbed twice this trip

    # The ship lands with 20 % less.
    belly = _fields(world, sailor_uid, "belly_num")[0]
    await call(sailor, "treasure.huntReturnByGold")
    assert _fields(world, sailor_uid, "belly_num")[0] == belly + int(config["reward_belly"]) * 80 // 100
    assert world.database.count("t_mail", [("reciever_uid", "=", sailor_uid), ("template_id", "=", 704)]) == 2


def test_rob_share() -> None:
    assert treasure.rob_share(30, 40) == 10
    assert treasure.rob_share(41, 40) == 10
    assert treasure.rob_share(46, 40) == 9
    assert treasure.rob_share(80, 40) == 5


async def test_auto_hunt(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 8706)
    uid = s.uid or 0
    assert await call(s, "treasure.autoHunt", uid, 1) == "err"  # no treasure elf
    row = elves.load(world, uid)
    row["va_elves"][treasure.TREASURE_ELF] = int(time.time()) + 86400
    elves.save(world, row)
    _always(monkeypatch, True)
    assert await call(s, "treasure.autoHunt", uid, 1) == "ok"
    info = treasure.load(world, uid)
    assert info["using_map_id"] == world.table("TREASURE_LEVEL")[1]["line"][1][4]  # climbed to the top
    conf = await call(s, "treasure.getTreasureAutoConf")
    assert conf == {"trea_type": 1, "status": "doing", "canChange": 0}
    # Landing starts the next trip.
    world.database.update(treasure.TABLE, {"return_end_time": int(time.time()) - 1}, [("uid", "=", uid)])
    info = treasure.load(world, uid)
    assert info["return_tid"] == 1 and info["hunt_aviable_num"] == 3
    await call(s, "treasure.stopAutoHunt")
    assert (await call(s, "treasure.getTreasureAutoConf"))["status"] == "stop"
