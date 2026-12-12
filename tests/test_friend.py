"""Friends: the list the town toolbar waits for, adding, blocking, removing, recommendations."""

from __future__ import annotations

from typing import Any

from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_friends(world: World) -> None:
    a = await _character(world, 8101, name="Nami")
    b = await _character(world, 8102, name="Zoro")
    c = await _character(world, 8103, name="Usopp")
    ua, ub, uc = a.uid or 0, b.uid or 0, c.uid or 0
    assert await call(a, "friend.getFriendList") == []

    info = await call(a, "friend.addFriend", ub)
    assert info["err"] == "ok" and info["fuid"] == ub and info["funame"] == "Zoro" and info["friend_type"] == 1
    assert (await call(a, "friend.addBlackList", uc))["friend_type"] == 2
    listed = await call(a, "friend.getFriendList")
    assert [(f["fuid"], f["friend_type"]) for f in listed] == [(ub, 1), (uc, 2)]
    assert set(listed[0]) == {"fuid", "friend_type", "funame", "status", "utid", "level", "group"}
    assert any(m["template_id"] == 401 for m in world.database.select("t_mail", ["template_id"], [("reciever_uid", "=", ub)]))

    # "best friends" (the team battle's robots): every friend of yours counts on this server, mutual or not
    best = await call(a, "friend.getBestFriend", 1, 10)
    assert list(best["userinfo"]) == [ub] and best["pagenum"] == 1
    await call(b, "friend.addFriend", ua)

    recommended = await call(c, "friend.recommendFriendList", 0, 10)
    assert {u["uid"] for u in recommended["userinfo"]} == {ua, ub}
    assert [f["fuid"] for f in await call(c, "friend.addRecommendFriendList", [ua])] == [ua]

    await call(a, "friend.delFriend", ub)
    assert [f["fuid"] for f in await call(a, "friend.getFriendList")] == [uc]
    try:
        await call(a, "friend.addFriend", ua)
        raise AssertionError("added oneself")
    except RpcError:
        pass


async def test_client_error_is_logged_once(world: World, caplog: Any) -> None:
    from test_user import new_session

    s = new_session(world)  # allowed before login
    for _ in range(3):
        assert await call(s, "debug.clientError", "TypeError: Error #1009\n\tat x()") is None
    assert sum("Error #1009" in r.getMessage() for r in caplog.records) == 1


async def test_online_notice(world: World) -> None:
    import asyncio

    from test_gameplay import _pushes

    from pirate_king_server.modules import friend, user

    a = await _character(world, 7791, name="Lister")
    b = await _character(world, 7792, name="Listed")
    friend._store(world, a.uid or 0, b.uid or 0, friend.FRIEND)
    sent = _pushes(a)
    friend.notify(b, user.Status.OFFLINE)
    await asyncio.sleep(0)
    assert (friend.PUSH_NOTIFY, [b.uid, user.Status.OFFLINE]) in sent
