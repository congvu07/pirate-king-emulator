"""The Olympics (``modules/olympic.py``)."""

from __future__ import annotations

import types
from datetime import datetime

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import olympic, switch, user
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World

DAY = datetime(2026, 5, 2).timestamp()  # a Saturday
START = olympic.start_time(DAY)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> types.SimpleNamespace:
    fake = types.SimpleNamespace(now=float(START))
    monkeypatch.setattr(olympic, "time", types.SimpleNamespace(time=lambda: fake.now))
    return fake


async def _player(world: World, pid: int, name: str, group_id: int) -> Session:
    s = await _character(world, pid, name=name)
    switch.open_switches(world, s.uid or 0, [olympic.SWITCH_ACTIVE])
    world.database.update(user.TABLE, {"group_id": group_id}, [("uid", "=", s.uid or 0)])
    return s


def _mails(world: World, uid: int) -> set[int]:
    return {int(r["template_id"]) for r in world.database.select("t_mail", ["template_id"],
                                                                  [("reciever_uid", "=", uid)])}


def test_schedule() -> None:
    expected = {10: olympic.SIGN_UP, 330: olympic.DELAY, 370: olympic.FINAL_16_PER, 500: olympic.FINAL_8_PER,
                730: olympic.FINAL_QUARTER, 790: olympic.FINAL_SEMI, 850: olympic.FINALS, 910: olympic.AWARDS,
                1000: olympic.OUT_RANGE, -10: olympic.OUT_RANGE}
    assert {k: olympic.stage(START + k) for k in expected} == expected
    assert olympic.is_olympic_time(START + 100) and not olympic.is_olympic_time(START + 2000)


async def test_tournament(world: World, clock: types.SimpleNamespace) -> None:
    a = await _player(world, 9801, "Ace", 1)
    b = await _player(world, 9802, "Bon", 2)
    c = await _player(world, 9803, "Cid", 3)
    clock.now = START + 10
    assert await call(a, "olympic.enterArena") == "ok"
    assert a.values["global.arenaId"] == 1 + olympic.OFF_SET
    assert await call(a, "olympic.signUp", 1, 0) == "ok"
    assert await call(a, "olympic.signUp", 1, 1) == "err"  # once
    with pytest.raises(RpcError):  # another camp's place
        await call(b, "olympic.signUp", 1, 0)
    assert await call(b, "olympic.signUp", 4, 0) == "ok"  # neutral
    ret = await call(c, "olympic.challenge", 4, 0)  # fight Bon for the neutral place
    assert ret["replay"] and ret["cd"] == int(clock.now) + world.table("OLYMPIC")["fight_cd"]
    winner = ret["winer"]["uid"]
    if winner != (c.uid or 0):
        assert await call(c, "olympic.challenge", 3, 0) == "cd"
        assert await call(c, "olympic.clearCdByGold") > 0
        assert await call(c, "olympic.signUp", 3, 0) == "ok"
    places = [p for p in olympic._places(world) if p["uid"]]
    assert len(places) in (2, 3)

    clock.now = START + 370  # the last 32: cheering opens
    olympic.run_due(world, clock.now)
    assert await call(c, "olympic.cheer", a.uid or 0) == "ok"
    assert await call(c, "olympic.cheer", a.uid or 0) == "err"  # once a day
    assert olympic.all_cheers(world, clock.now) == {a.uid or 0: 1}

    clock.now = START + 1100  # everything after
    olympic.run_due(world, clock.now)
    ranks = {p["uid"]: p["final_rank"] for p in olympic._places(world) if p["uid"]}
    assert sorted(ranks.values()).count(olympic.CHAMPION) == 1
    champion = next(uid for uid, rank in ranks.items() if rank == olympic.CHAMPION)
    assert olympic.MAIL_TOP[1] in _mails(world, champion)
    for uid, rank in ranks.items():
        assert olympic.MAIL_TOP[rank] in _mails(world, uid)
    assert olympic.MAIL_LUCKY in _mails(world, c.uid or 0)  # the only cheerer is drawn
    info = await call(a, "olympic.getFightInfo")
    assert info["now"] == olympic.OUT_RANGE and set(info["info"]) == set(ranks)
    assert {e["final_rank"] for e in info["info"].values()} == set(ranks.values())
    # Saturday: the points are shared out from the jackpot and start again
    assert all(olympic._record(world, uid, clock.now)["integral"] == 0 for uid in ranks)
    assert olympic.MAIL_PRIZE_POOL in _mails(world, champion)
    olympic.run_due(world, clock.now)  # each job once
    assert world.database.count("t_mail", [("reciever_uid", "=", champion),
                                           ("template_id", "=", olympic.MAIL_TOP[1])]) == 1


async def test_ranking(world: World, clock: types.SimpleNamespace) -> None:
    a = await _player(world, 9811, "Ray", 1)
    b = await _player(world, 9812, "Sol", 2)
    olympic._add_integral(world, a.uid or 0, 10, clock.now)
    olympic._add_integral(world, b.uid or 0, 20, clock.now)
    assert await call(a, "olympic.getSelfOrder") == 2
    top = await call(a, "olympic.getTop", 0, 10)
    assert [t["uid"] for t in top] == [b.uid, a.uid] and top[0]["uname"] == "Sol"
    assert await call(a, "olympic.getJackPot") == olympic.MIN_USER_LEVEL * world.table("OLYMPIC")["Jackpot_min"]
