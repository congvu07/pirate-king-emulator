"""Vassals (``modules/vassal.py``)."""

from __future__ import annotations

import asyncio

import pytest
from test_gameplay import _character, _pushes
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import port, switch, user, vassal
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World


async def _in_port(world: World, pid: int, name: str, port_id: int = 1) -> Session:
    s = await _character(world, pid, name=name)
    uid = s.uid or 0
    switch.open_switches(world, uid, [vassal.SWITCH_VASSAL])
    port.move_into_port(world, uid, port_id)
    return s


async def test_conquer_train_relieve(world: World) -> None:
    a = await _in_port(world, 9601, "Master")
    b = await _in_port(world, 9602, "Vassal")
    c = await _in_port(world, 9603, "Faraway", port_id=2)
    ua, ub = a.uid or 0, b.uid or 0
    assert (await call(a, "vassal.conquer", c.uid))["ret"] == "port_err"

    ret = await call(a, "vassal.conquer", ub)
    assert ret["ret"] == "ok" and ret["costExecution"] == 1 and ret["atk"]["fightRet"]
    won = bool(ret["add_vassal"])
    assert (ub in vassal.vassals_of(world, ua)) is won
    if not won:  # the fight can go either way between two new characters
        vassal._set(world, ua, ub, status=vassal.STATUS_OK)

    everything = await call(a, "vassal.getVassalAll")
    assert [v["uid"] for v in everything["vassal"]] == [ub] and everything["master"] == {}
    assert (await call(b, "vassal.getVassalAll"))["master"]["uid"] == ua
    info = await call(a, "vassal.getInfoByUid", ub)
    assert info["master"] == {"uid": ua, "uname": "Master"} and info["user"]["uname"] == "Vassal"

    belly = int(user.get_fields(world, ub, ["belly_num"])["belly_num"])
    trained = await call(a, "vassal.train", 1, ub)
    assert trained["ret"] == "ok" and trained["master_belly"] > 0
    assert int(user.get_fields(world, ub, ["belly_num"])["belly_num"]) == belly + trained["vassal_belly"]
    assert (await call(a, "vassal.train", 1, c.uid))["ret"] == "invalid"
    assert (await call(a, "vassal.conquer", ub))["ret"] == "max_vassal"  # one vassal at level 1, checked first

    sent = _pushes(b)
    assert await call(a, "vassal.relieve", ub) == "ok"
    assert vassal.vassals_of(world, ua) == {}
    await asyncio.sleep(0)  # pushes to another player go out as tasks
    assert ("re.vassal.getChangeVassal", {"add": [], "del": {"master": [ua]}}) in sent


async def test_revolt(world: World) -> None:
    a = await _in_port(world, 9611, "Master")
    b = await _in_port(world, 9612, "Rebel")
    ua, ub = a.uid or 0, b.uid or 0
    vassal._set(world, ua, ub, status=vassal.STATUS_OK)
    ret = await call(b, "vassal.conquer", ua)
    won = ret["del_mst"] == ua
    assert ret["ret"] == "ok" and ret["costExecution"] == (1 if won else 0)
    assert (ub in vassal.vassals_of(world, ua)) is not won
    templates = {m["template_id"] for m in world.database.select("t_mail", ["template_id"], [("reciever_uid", "=", ub)])}
    assert vassal.MAIL_REVOLT_MASTER[won] in templates


async def test_moving_port_frees_vassals(world: World) -> None:
    a = await _in_port(world, 9621, "Master")
    b = await _in_port(world, 9622, "Vassal")
    ua, ub = a.uid or 0, b.uid or 0
    vassal._set(world, ua, ub, status=vassal.STATUS_OK)
    port.move_into_port(world, ua, 2)
    assert vassal.vassals_of(world, ua) == {} and vassal.master_row(world, ub) is None
    moved = world.database.select("t_mail", ["va_extra"], [("reciever_uid", "=", ua), ("template_id", "=", 5)])
    assert len(moved) == 1 and moved[0]["va_extra"]["data"][1]["uid"] == ub


async def test_camp_move(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    for row in world.table("BOSS").values():  # no world boss running
        monkeypatch.setitem(row, "activity_end_time", 0)
    from pirate_king_server.modules import olympic

    monkeypatch.setattr(olympic, "is_olympic_time", lambda now=None: False)
    s = await _in_port(world, 9631, "Mover")
    uid = s.uid or 0
    await call(s, "user.setGroup", 1)
    conf = world.table("GROUP_TRANSFER")
    with pytest.raises(RpcError):
        await call(s, "user.groupTransferByGold", 1, conf["gold_base"])  # same camp
    with pytest.raises(RpcError):
        await call(s, "user.groupTransferByGold", 2, 0)  # the free moves ended long ago
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    assert await call(s, "user.groupTransferByGold", 2, conf["gold_base"]) == "ok"
    assert int(user.get_fields(world, uid, ["group_id", "gold_num"])["group_id"]) == 2
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - int(conf["gold_base"])
    second = int(conf["gold_base"]) + int(conf["gold_ics"])  # each paid move costs gold_ics more
    with pytest.raises(RpcError):
        await call(s, "user.groupTransferByGold", 3, second + 1)
    assert await call(s, "user.groupTransferByGold", 3, second) == "ok"
    with pytest.raises(RpcError):  # no camp move items
        await call(s, "user.groupTransferByItem", 1)


async def test_desktop_client_gift(world: World) -> None:
    s = await _character(world, 9641, name="Desk")
    ret = await call(s, "user.getOPClientReward")
    assert ret["ret"] == "ok" and ret["grid"]
    with pytest.raises(RpcError):
        await call(s, "user.getOPClientReward")
    with pytest.raises(RpcError):
        await call(s, "user.getPayReward")


async def test_harbour_attack(world: World) -> None:
    from pirate_king_server.modules import user_attack

    a = await _in_port(world, 9651, "Raider")
    b = await _in_port(world, 9652, "Target")
    ua, ub = a.uid or 0, b.uid or 0
    switch.open_switches(world, ua, [user_attack.SWITCH_PORT_ATTACK])
    assert (await call(a, "user.attack", ub))["error_code"] == 10004
    switch.open_switches(world, ub, [user_attack.SWITCH_PORT_ATTACK])
    world.database.update(user.TABLE, {"group_id": 1}, [("uid", "=", ua)])
    world.database.update(user.TABLE, {"group_id": 1}, [("uid", "=", ub)])
    assert (await call(a, "user.attack", ub))["error_code"] == 10100  # same camp
    world.database.update(user.TABLE, {"group_id": 2, "vip": 0, "fight_cdtime": 0}, [("uid", "=", ub)])
    world.database.update(user.TABLE, {"vip": 0, "fight_cdtime": 0}, [("uid", "=", ua)])
    ret = await call(a, "user.attack", ub)
    assert ret["error_code"] == 10000 and ret["fight_ret"]
    mails = world.database.select("t_mail", ["template_id"], [("reciever_uid", "IN", [ua, ub]),
                                                             ("template_id", "IN", [301, 302, 303, 304])])
    assert len(mails) == 2
    assert (await call(a, "user.attack", ub))["error_code"] in (10001, 10002)  # protected or fight wait
    assert user_attack._prestige(30, 30, 0, False) == 5 and user_attack._prestige(30, 30, 0, True) == 10
