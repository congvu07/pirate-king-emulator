"""Impel Down (``modules/impeldown.py``)."""

from __future__ import annotations

from typing import Any

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import battle, impeldown, jewelry, switch, user
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World


async def _ready(world: World, pid: int, name: str = "Luffy") -> Session:
    s = await _character(world, pid, name=name)
    switch.open_switches(world, s.uid or 0, [impeldown.SWITCH_IMPEL_DOWN])
    return s


def _fake_fights(monkeypatch: pytest.MonkeyPatch, appraisals: list[str], seen: list[Any] | None = None) -> None:
    def do_hero(world: World, f1: Any, f2: Any, round_type: int, callback: Any = None, *_: Any) -> dict[str, Any]:
        if seen is not None:
            seen.append(f1)
        server: dict[str, Any] = {"appraisal": appraisals.pop(0), "brid": 7, "team1": []}
        if callback is not None:
            server["reward"] = callback(server)
        return {"server": server, "client": "record"}

    monkeypatch.setattr(battle, "do_hero", do_hero)


async def test_closed_until_the_switch(world: World) -> None:
    s = await _character(world, 9101)
    with pytest.raises(RpcError):
        await call(s, "impeldown.getImpelDownInfo")


async def test_climb_and_lose(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 9102)
    uid = s.uid or 0
    info = await call(s, "impeldown.getImpelDownInfo")
    assert info["coins"] == 5 and info["floor"] == 1 and info["va_impel_info"]["progress"] == {1: 1}
    assert (info["prize_times"], info["gold_prize_times"]) == impeldown._vip_prizes(world, uid)

    _fake_fights(monkeypatch, ["A", "A", "F"])
    got = await call(s, "impeldown.savingAce", 1)
    assert got["appraisal"] == battle.APPRAISAL["A"] and got["fightRet"] == "record"
    assert got["reward"]["stone"] == {"elements": 4, "energy": 0}  # floor 1's first win
    assert jewelry.load(world, uid)["element"] == 4
    info = impeldown.load(world, uid)
    assert info["va_impel_info"]["progress"] == {1: 2} and info["floor"] == 1
    with pytest.raises(RpcError):  # floor 3 is not reached yet
        await call(s, "impeldown.savingAce", 3)
    await call(s, "impeldown.savingAce", 2)
    info = impeldown.load(world, uid)
    assert info["va_impel_info"]["progress"] == {1: 3} and info["floor"] == 2
    await call(s, "impeldown.savingAce", 2)  # lost: a try is gone
    assert impeldown.load(world, uid)["coins"] == 4

    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    assert await call(s, "impeldown.buyChallengeTime") == "ok"
    assert impeldown.load(world, uid)["coins"] == 5
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - 5

    top = await call(s, "impeldown.getTop", 0, 10)
    assert top["self"] == 1 and [r["uid"] for r in top["top"]] == [uid]
    assert await call(s, "impeldown.getTop", 0, 0) == "err"


async def test_npc_floor(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 9103, "Ace")
    uid = s.uid or 0
    info = impeldown.load(world, uid)
    info["va_impel_info"]["progress"][1] = 3  # floor 3 is fought with NPCs
    impeldown.save(world, info)
    npcs = await call(s, "impeldown.refreshNpcList", 3)
    assert len(npcs) == 10 and all(n["skill"] for n in npcs.values())
    with pytest.raises(RpcError):  # once a day for free
        await call(s, "impeldown.refreshNpcList", 3)
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    assert len(await call(s, "impeldown.refreshNpcListByGold", 3)) == 10
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - 10

    npcs = impeldown.load(world, uid)["va_impel_info"]["npc_info"][3]["npc_list"]
    fid = next(iter(world.table("FORMATION")))
    order = [int(i) for i in world.table("FORMATION")[fid]["order"].values()]
    seen: list[Any] = []
    _fake_fights(monkeypatch, ["S"], seen)
    with pytest.raises(RpcError):  # NPCs are needed
        await call(s, "impeldown.savingAce", 3)
    first = next(iter(npcs))
    heroes = {order[0]: first}
    await call(s, "impeldown.savingAce", 3, heroes, fid)
    fighters = seen[0]["arrHero"]
    assert [f["hid"] for f in fighters.values()] == [first]
    assert impeldown.load(world, uid)["va_impel_info"]["progress"][1] == 4
    with pytest.raises(RpcError):  # not one of the drawn NPCs
        await call(s, "impeldown.savingAce", 4, {order[0]: 1999011 if first != 1999011 else 1999012}, fid)


async def test_prize(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 9104, "Sabo")
    uid = s.uid or 0
    info = impeldown.load(world, uid)
    info["va_impel_info"]["progress"][1] = 3  # floors 1 and 2 beaten
    impeldown.save(world, info)
    monkeypatch.setattr(impeldown, "_roll", lambda: impeldown.LITTLE_WHITE_PERCENT)
    before = jewelry.load(world, uid)["element"]
    world.database.update(user.TABLE, {"vip": 0}, [("uid", "=", uid)])  # characters here start at VIP 9
    world.database.update(impeldown.TABLE, {"prize_time": 0, "gold_prize_time": 0}, [("uid", "=", uid)])
    got = await call(s, "impeldown.getPrize")
    assert jewelry.load(world, uid)["element"] == before + 8
    assert got["info"]["prize_times"] == 1 and got["info"]["hidden_floor_id"] == 0
    await call(s, "impeldown.getPrize")
    with pytest.raises(RpcError):  # VIP 0: two free prizes, no gold ones
        await call(s, "impeldown.getPrize")


async def test_real_fights(world: World) -> None:
    s = await _ready(world, 9105, "Jinbe")
    uid = s.uid or 0
    got = await call(s, "impeldown.savingAce", 1)
    assert got["appraisal"] in battle.APPRAISAL.values() and got["fightRet"]
    info = impeldown.load(world, uid)
    info["va_impel_info"]["progress"][1] = 3
    impeldown.save(world, info)
    npcs = await call(s, "impeldown.refreshNpcList", 3)
    fid = next(iter(world.table("FORMATION")))
    order = [int(i) for i in world.table("FORMATION")[fid]["order"].values()]
    heroes = dict(zip(order, list(npcs)[:5], strict=False))
    got = await call(s, "impeldown.savingAce", 3, heroes, fid)
    assert got["fightRet"]
