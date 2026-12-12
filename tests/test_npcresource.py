"""New-world resource mines (``modules/npcresource.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import npcresource, user
from pirate_king_server.rpc import Session
from pirate_king_server.world import World


@pytest.fixture(autouse=True)
def _always_open(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    conf = world.table("NPC_RES")
    monkeypatch.setitem(conf, "start_time", 0)
    monkeypatch.setitem(conf, "end_time", 235959)


async def _miner(world: World, pid: int, name: str, level: int = 60) -> Session:
    s = await _character(world, pid, name=name)
    master = user.get_fields(world, s.uid or 0, ["master_hid"])["master_hid"]
    world.database.update("t_hero", {"level": level}, [("hid", "=", master)])
    world.database.update(user.TABLE, {"vip": 0, "fight_cdtime": 0}, [("uid", "=", s.uid or 0)])
    return s


def _held(world: World, uid: int) -> list[dict[str, int]]:
    return [dict(r) for r in world.database.select(npcresource.INFO_TABLE, npcresource.INFO_FIELDS,
                                                    [("uid", "=", uid)])]


def test_open_time(world: World) -> None:
    conf = world.table("NPC_RES")
    conf["start_time"], conf["end_time"] = 80000, 220000
    from datetime import datetime

    assert npcresource.is_open(world, datetime(2026, 5, 1, 9).timestamp())
    assert not npcresource.is_open(world, datetime(2026, 5, 1, 23).timestamp())
    assert not npcresource.is_open(world, datetime(2026, 5, 1, 7, 59).timestamp())


async def test_page_and_enter(world: World) -> None:
    s = await _miner(world, 9701, "Miner")
    mines = await call(s, "npcresource.resourceInfo", 1)
    assert len(mines) == len(world.table("NPC_RES")["res_id_attr_ary"][1])
    assert {m["uid"] for m in mines} == {npcresource.NPC_UID}
    assert len({m["pirate_id"] for m in mines}) == len(mines)  # no crew twice
    assert npcresource.server_level(world) == world.table("NPC_RES")["enter_min_level"]
    info = await call(s, "npcresource.enterNpcResource")
    assert info["resinfo"] == [] and info["selfinfo"]["occupy_count"] == world.table("NPC_RES")["occupy_count"]
    assert s.values["global.arenaId"] == npcresource.ARENA_ID
    await call(s, "npcresource.leaveNpcResource")
    assert "global.arenaId" not in s.values


async def test_occupy_defend_expire(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _miner(world, 9702, "Holder")
    uid = s.uid or 0
    await call(s, "npcresource.resourceInfo", 1)
    monkeypatch.setattr(npcresource, "_fight", lambda *a, **k: (_result(), True))
    ret = await call(s, "npcresource.attackResourceByUser", 1, 1)
    assert ret["ret_code"] == npcresource.ERROR_OK and ret["attack_success"] is True
    (mine,) = _held(world, uid)
    # rpcfw checks the protection before whose mine it is
    assert await call(s, "npcresource.attackResourceByUser", 1, 1) == {"ret_code": npcresource.ERROR_PROTECT_TIME}

    interval = world.table("NPC_RES")["plunder_count"]
    start = mine["occupy_time"]
    monkeypatch.setattr(npcresource, "_fight", lambda *a, **k: (_result(), False))  # the crew loses twice
    npcresource.run_due(world, None, start + 2 * interval)
    (mine,) = _held(world, uid)
    assert mine["npc_count"] == 2 and mine["next_npc_timer"] == start + 3 * interval

    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    monkeypatch.setattr(npcresource, "_fight", lambda *a, **k: (_result(), False))
    npcresource.run_due(world, None, start + world.table("NPC_RES")["max_occypy_time"] + 1)
    assert _held(world, uid) == []
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) > belly
    mails = {r["template_id"] for r in world.database.select("t_mail", ["template_id"], [("reciever_uid", "=", uid)])}
    assert npcresource.MAIL_EXPIRE in mails
    log = (await call(s, "npcresource.enterNpcResource"))["selfinfo"]["va_battle_info"]
    assert log[0]["type"] == npcresource.BATTLE_DEFEND_OK and len(log) < npcresource.MAX_BATTLE_COUNT  # capped


async def test_lost_defence_and_take_over(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    a = await _miner(world, 9703, "First")
    b = await _miner(world, 9704, "Second")
    ua, ub = a.uid or 0, b.uid or 0
    await call(a, "npcresource.resourceInfo", 1)
    monkeypatch.setattr(npcresource, "_fight", lambda *a, **k: (_result(), True))
    await call(a, "npcresource.attackResourceByUser", 1, 2)
    assert (await call(b, "npcresource.attackResourceByUser", 1, 2))["ret_code"] == npcresource.ERROR_PROTECT_TIME
    world.database.update(npcresource.INFO_TABLE, {"occupy_time": _held(world, ua)[0]["occupy_time"] - 400},
                          [("uid", "=", ua)])
    world.database.update(npcresource.INFO_TABLE, {"next_npc_timer": 0}, [("uid", "=", ua)])
    assert (await call(b, "npcresource.attackResourceByUser", 1, 2))["attack_success"] is True
    assert _held(world, ua) == [] and len(_held(world, ub)) == 1
    mails = {r["template_id"] for r in world.database.select("t_mail", ["template_id"], [("reciever_uid", "=", ua)])}
    assert npcresource.MAIL_ROB_SUCCESS in mails

    monkeypatch.setattr(npcresource, "_fight", lambda *a, **k: (_result(), True))  # the crew wins
    (mine,) = _held(world, ub)
    npcresource.run_due(world, None, mine["next_npc_timer"])
    assert _held(world, ub) == []
    assert npcresource.MAIL_DEF_FAIL in {r["template_id"] for r in world.database.select(
        "t_mail", ["template_id"], [("reciever_uid", "=", ub)])}


async def test_plunder_and_give_up(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _miner(world, 9705, "Robber")
    uid = s.uid or 0
    await call(s, "npcresource.resourceInfo", 1)
    monkeypatch.setattr(npcresource, "_fight", lambda *a, **k: (_result(), False))
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    ret = await call(s, "npcresource.plunderResource", 1, 3)
    assert ret["success"] is False and ret["belly"] > 0 and ret["plunder_cool_time"] > 0
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) == belly + ret["belly"]
    assert (await call(s, "npcresource.plunderResource", 1, 3))["success"] is False  # failure wait
    assert await call(s, "npcresource.givenUpNpcResource", 1, 3) == {"success": False, "belly": 0}

    world.database.update(user.TABLE, {"fight_cdtime": 0}, [("uid", "=", uid)])
    monkeypatch.setattr(npcresource, "_fight", lambda *a, **k: (_result(), True))
    await call(s, "npcresource.attackResourceByUser", 1, 3)
    ret = await call(s, "npcresource.givenUpNpcResource", 1, 3)
    assert ret["success"] is True and ret["belly"] > 0 and _held(world, uid) == []


async def test_npc_attack_now(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _miner(world, 9706, "Caller")
    uid = s.uid or 0
    await call(s, "npcresource.resourceInfo", 1)
    monkeypatch.setattr(npcresource, "_fight", lambda *a, **k: (_result(), True))
    await call(s, "npcresource.attackResourceByUser", 1, 4)
    monkeypatch.setattr(npcresource, "_fight", lambda *a, **k: (_result(), False))  # the crew loses
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    ret = await call(s, "npcresource.doNpcAttackNow", 1, 4)
    assert ret["ret_code"] == npcresource.ERROR_OK and ret["cost"] == 50 * 60
    assert _held(world, uid)[0]["npc_count"] == 1
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) == belly - 50 * 60
    assert await call(s, "npcresource.doNpcAttackNow", 1, 4) is None  # the wait


def _result() -> dict[str, object]:
    return {"server": {"brid": 1, "appraisal": "S"}, "client": "replay"}


async def test_real_crew_fight(world: World) -> None:
    s = await _miner(world, 9707, "Fighter")
    await call(s, "npcresource.resourceInfo", 1)
    ret = await call(s, "npcresource.plunderResource", 1, 5)
    assert ret["brid"] > 0 and ret["client"] and ret["appraisal"]
    world.database.update(user.TABLE, {"fight_cdtime": 0}, [("uid", "=", s.uid or 0)])
    ret = await call(s, "npcresource.attackResourceByUser", 1, 6)
    assert ret["ret_code"] == npcresource.ERROR_OK and ret["fight_ret"]
