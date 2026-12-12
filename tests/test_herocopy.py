"""Hero campaign (``modules/herocopy.py``)."""

from __future__ import annotations

from typing import Any

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.battle.hero import HeroCreature
from pirate_king_server.modules import battle, city, hero, herocopy, user
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World

FIRST = herocopy.FIRST_COPY_ID


async def _ready(world: World, pid: int) -> Session:
    s = await _character(world, pid)
    uid = s.uid or 0
    city._add_enter_town(world, uid, herocopy.WATER_TOWN_ID)
    return s


async def _bring(s: Session, monkeypatch: pytest.MonkeyPatch, htid: int) -> None:
    """Recruit ``htid`` and put it in the formation used by the fights."""
    world, uid = s.world, s.uid or 0
    hero.add_new_hero_to_pub(world, uid, htid)
    await call(s, "hero.recruit", htid)
    hid = next(int(r["hid"]) for r in hero.recruited(world, uid).values() if int(r["htid"]) == htid)
    original = herocopy.user_formation

    def formation(w: World, u: int) -> list[Any]:
        row = hero.get_row(w, hid)
        assert row is not None
        slots = list(original(w, u))
        slots[slots.index(None)] = HeroCreature(w, row)  # the first empty formation slot
        return slots

    monkeypatch.setattr(herocopy, "user_formation", formation)


def _fake_fights(monkeypatch: pytest.MonkeyPatch, appraisals: list[str]) -> None:
    def do_hero(world: World, f1: Any, f2: Any, round_type: int, callback: Any = None, *_: Any) -> dict[str, Any]:
        if callback is not None:
            callback({"team1": []})
        return {"server": {"appraisal": appraisals.pop(0), "brid": 1}, "client": "record"}

    monkeypatch.setattr(battle, "do_hero", do_hero)


async def test_opens_in_water_seven(world: World) -> None:
    s = await _character(world, 8301)
    with pytest.raises(RpcError):
        await call(s, "herocopy.getHeroCopyInfo")
    city._add_enter_town(world, s.uid or 0, herocopy.WATER_TOWN_ID)
    info = await call(s, "herocopy.getHeroCopyInfo")
    assert list(info) == [FIRST] and info[FIRST]["is_over"] == 0
    assert await call(s, "herocopy.getAllCopiesID") == [FIRST]
    assert await call(s, "herocopy.getHeroCopyInfoByID", 300002) == []
    with pytest.raises(RpcError):  # its hero (30038) is not owned
        await call(s, "herocopy.enterHeroCopy", 300002)


async def test_run(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 8302)
    uid = s.uid or 0
    assert await call(s, "herocopy.enterHeroCopy", FIRST) == "ok"
    row = herocopy.load(world, uid)[FIRST]
    assert row["coins"] == 3 and row["va_copy_info"]["progress"] == 300001
    with pytest.raises(RpcError):  # the stage's hero (10022) is not in the formation
        await call(s, "herocopy.attack", 300001)
    await _bring(s, monkeypatch, 10022)
    ret = await call(s, "herocopy.attack", 300001)  # a real fight
    assert set(ret) == {"fightRet", "cd", "appraisal"}

    await call(s, "herocopy.leaveHeroCopy")
    await call(s, "herocopy.enterHeroCopy", FIRST)
    _fake_fights(monkeypatch, ["E"] + ["A"] * 10)
    await call(s, "herocopy.attack", 300001)
    assert herocopy.load(world, uid)[FIRST]["coins"] == 2
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    assert await call(s, "herocopy.byCoin", FIRST) == 10
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - 10
    army = 300001
    for _ in range(10):
        await call(s, "herocopy.attack", army)
        army = herocopy.load(world, uid)[FIRST]["va_copy_info"]["progress"]
    row = herocopy.load(world, uid)[FIRST]
    assert len(row["va_copy_info"]["defeat_id_times"]) == 10 and row["is_over"] == 1


async def test_owning_the_hero_opens_its_stage(world: World) -> None:
    s = await _ready(world, 8303)
    uid = s.uid or 0
    va = user._va_user(world, uid)
    va["heroes"] = [*va.get("heroes", []), 30038]
    world.database.update("t_user", {"va_user": va}, [("uid", "=", uid)])
    assert await call(s, "herocopy.enterHeroCopy", 300002) == "ok"
    assert 300002 in await call(s, "herocopy.getAllCopiesID")
