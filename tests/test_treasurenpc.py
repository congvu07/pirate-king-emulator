"""NPC treasure ships (``modules/treasurenpc.py``)."""

from __future__ import annotations

import datetime
from typing import Any

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import battle, treasure, treasurenpc, user
from pirate_king_server.world import World


def _at(hour: int, minute: int = 0) -> int:
    today = datetime.datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0)
    return int(today.timestamp())


def test_windows(world: World) -> None:
    assert treasurenpc.window(world, _at(8, 59)) is None
    assert treasurenpc.window(world, _at(9, 0)) == (_at(9), _at(10, 30))
    assert treasurenpc.window(world, _at(10, 45)) is None
    assert treasurenpc.window(world, _at(10, 45), treasurenpc.RETURN_TIME) == (_at(9), _at(10, 30))
    assert treasurenpc.window(world, _at(19, 30)) == (_at(19), _at(20, 30))


async def test_ship_and_robbery(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 9921)
    uid = s.uid or 0
    assert treasurenpc.boats(world, _at(8)) == []
    monkeypatch.setattr(treasurenpc.random, "randint", lambda low, high: 0)  # the ship comes home at once
    now = _at(9, 10)
    ships = treasurenpc.boats(world, now)
    assert len(ships) == 1 and ships[0]["return_begin_time"] == now
    assert treasurenpc.boats(world, now + 60) == ships  # made once per window

    monkeypatch.setattr(treasurenpc.time, "time", lambda: now + 60)
    assert await call(s, "treasurenpc.getHasTreasureNpc") == "yes"
    assert (await call(s, "treasurenpc.getTreasureNpc"))["npc_boat"] == ships

    def do_hero(world: World, f1: Any, f2: Any, round_type: int, callback: Any = None, *_: Any) -> dict[str, Any]:
        server: dict[str, Any] = {"appraisal": "A", "brid": 1}
        server["reward"] = callback(server)
        return {"server": server, "client": "record"}

    monkeypatch.setattr(battle, "do_hero", do_hero)
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    boat_id = ships[0]["npc_boat_id"]
    got = await call(s, "treasurenpc.huntTreasureNpc", boat_id)
    reward = int(world.table("NPC_BOAT")[boat_id]["npc_boat_rob_succ_rewards"][0])
    assert got["ret"] == "ok" and got["belly"] == reward and got["fightRet"] == "record"
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) == belly + reward
    assert treasure.load(world, uid)["npc_rob_cnt"] == 0
    assert await call(s, "treasurenpc.huntTreasureNpc", boat_id) == {"ret": "err"}  # once a day


async def test_real_fight(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 9922)
    monkeypatch.setattr(treasurenpc.random, "randint", lambda low, high: 0)
    now = _at(14, 5)
    ships = treasurenpc.boats(world, now)
    monkeypatch.setattr(treasurenpc.time, "time", lambda: now + 1)
    got = await call(s, "treasurenpc.huntTreasureNpc", ships[0]["npc_boat_id"])
    assert got["ret"] in ("ok", "hp")
    if got["ret"] == "ok":
        assert got["fightRet"] and got["appraisal"] in battle.APPRAISAL.values()


async def test_show_up_notices(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from pirate_king_server.modules import chat_template

    told: list[bool] = []
    monkeypatch.setattr(chat_template, "npc_treasure", lambda w, begin: told.append(begin))
    monkeypatch.setattr(treasurenpc.random, "randint", lambda low, high: 0)
    ship = treasurenpc.boats(world, _at(14, 5))[0]
    treasurenpc.show_up(world, int(ship["npc_boat_id"]))
    treasurenpc._on_timer(world, int(ship["npc_boat_id"]), "out")
    assert told == [True, False]
