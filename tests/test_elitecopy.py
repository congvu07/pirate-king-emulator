"""Elite campaign (``modules/elitecopy.py``)."""

from __future__ import annotations

from typing import Any

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import battle, elitecopy, switch, user
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World

FIRST = elitecopy.FIRST_COPY_ID


def _gold(world: World, uid: int) -> int:
    return int(user.get_fields(world, uid, ["gold_num"])["gold_num"])


def _fake_fights(monkeypatch: pytest.MonkeyPatch, appraisals: list[str]) -> None:
    """Replace the battle: each fight ends with the next appraisal of the list."""

    def do_hero(world: World, f1: Any, f2: Any, round_type: int, callback: Any = None, *_: Any) -> dict[str, Any]:
        if callback is not None:
            callback({"team1": []})
        return {"server": {"appraisal": appraisals.pop(0), "brid": 1}, "client": "record"}

    monkeypatch.setattr(battle, "do_hero", do_hero)


async def _ready(world: World, pid: int) -> Session:
    s = await _character(world, pid)
    uid = s.uid or 0
    switch.open_switches(world, uid, [elitecopy.SWITCH_ACTIVE])
    elitecopy.open_new(world, uid, FIRST)
    return s


async def test_info_and_entering(world: World) -> None:
    s = await _character(world, 8201)
    uid = s.uid or 0
    info = await call(s, "elitecopy.getEliteCopyInfo")
    assert info["progress"] == 0 and info["va_copy_info"] == {} and info["challenge_times"] == 5
    assert info["max_coin"] == 3 and "coins" not in info
    elitecopy.open_new(world, uid, FIRST)
    assert (await call(s, "elitecopy.getEliteCopyInfo"))["progress"] == FIRST
    with pytest.raises(RpcError):  # the activities button (switch 21) is still closed
        await call(s, "elitecopy.enterEliteCopy", FIRST)
    switch.open_switches(world, uid, [elitecopy.SWITCH_ACTIVE])
    with pytest.raises(RpcError):  # not opened yet
        await call(s, "elitecopy.enterEliteCopy", FIRST + 1)
    assert await call(s, "elitecopy.enterEliteCopy", FIRST) == "ok"
    row = elitecopy.load(world, uid)
    assert row["va_copy_info"][FIRST]["enemy_id"] == 200001 and row["coins"] == 3
    assert await call(s, "elitecopy.leaveEliteCopy") == "ok"
    assert elitecopy.load(world, uid)["va_copy_info"][FIRST]["enemy_id"] == 0


async def test_a_real_fight_answers(world: World) -> None:
    s = await _ready(world, 8202)
    await call(s, "elitecopy.enterEliteCopy", FIRST)
    ret = await call(s, "elitecopy.attack", 200001)
    assert set(ret) == {"fightRet", "appraisal", "cd", "reward"} and isinstance(ret["fightRet"], str)
    with pytest.raises(RpcError):  # not the run's army
        await call(s, "elitecopy.attack", 200003)


async def test_clearing_a_stage(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 8203)
    uid = s.uid or 0
    elitecopy.open_new(world, uid, FIRST + 1)
    await call(s, "elitecopy.enterEliteCopy", FIRST)
    _fake_fights(monkeypatch, ["E", "A", "A", "A", "A", "S"])
    assert (await call(s, "elitecopy.attack", 200001))["reward"] == []
    assert elitecopy.load(world, uid)["coins"] == 2  # a loss costs a life
    gold = _gold(world, uid)
    assert await call(s, "elitecopy.byCoin") == 10
    assert _gold(world, uid) == gold - 10 and elitecopy.load(world, uid)["coins"] == 3
    with pytest.raises(RpcError):
        await call(s, "elitecopy.byCoin")  # lives are full
    with pytest.raises(RpcError):
        await call(s, "elitecopy.enterEliteCopy", FIRST + 1)  # the first stage is not cleared
    before = user.get_fields(world, uid, ["belly_num", "experience_num"])
    for army in range(200001, 200005):
        await call(s, "elitecopy.attack", army)
    last = await call(s, "elitecopy.attack", 200005)
    assert set(last["reward"]) == {"item", "bag"}
    after = user.get_fields(world, uid, ["belly_num", "experience_num"])
    assert after["belly_num"] == before["belly_num"] + 10000
    assert after["experience_num"] == before["experience_num"] + 1000
    row = elitecopy.load(world, uid)
    assert row["va_copy_info"][FIRST]["is_end"] == 1 and row["progress"] == FIRST + 1 and row["challenge_times"] == 4
    (passer,) = await call(s, "elitecopy.getPassUsers", FIRST)
    assert passer["uid"] == uid and passer["uname"] == "Luffy"

    # Sweeping the cleared stage for gold (free at VIP 9).
    gold = _gold(world, uid)
    swept = await call(s, "elitecopy.passByGold", FIRST)
    assert set(swept) == {"item", "bag"} and _gold(world, uid) == gold
    assert elitecopy.load(world, uid)["challenge_times"] == 3
    with pytest.raises(RpcError):
        await call(s, "elitecopy.passByGold", FIRST + 1)  # not cleared


async def test_tries_refill_each_day(world: World) -> None:
    s = await _ready(world, 8204)
    uid = s.uid or 0
    row = elitecopy.load(world, uid)
    row["challenge_times"], row["challenge_time"] = 0, row["challenge_time"] - 3 * 86400
    elitecopy.save(world, row)
    assert (await call(s, "elitecopy.getEliteCopyInfo"))["challenge_times"] == 15
    row = elitecopy.load(world, uid)
    row["challenge_time"] -= 30 * 86400
    elitecopy.save(world, row)
    assert (await call(s, "elitecopy.getEliteCopyInfo"))["challenge_times"] == 25  # TOP_LIMIT


async def test_beating_the_opening_army_opens_the_stage(world: World) -> None:
    s = await _character(world, 8205)
    uid = s.uid or 0
    assert elitecopy.opened_by(world, 321) == [FIRST]
    from pirate_king_server.modules import copy

    copy._open_after(world, uid, copy.Copies(world, uid), 321, first_time=True)
    assert FIRST in elitecopy.load(world, uid)["va_copy_info"]
    assert await call(s, "user.getOtherUserRctHeroes", uid) is not None
