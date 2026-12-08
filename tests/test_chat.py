"""Chat and item links (``modules/chat.py``)."""

from __future__ import annotations

import asyncio
import time

import pytest
from test_gameplay import _character, _pushes
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.content.wordfilter import WordFilter
from pirate_king_server.modules import bag, chat, city, item, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def _level(world: World, uid: int, level: int) -> None:
    world.database.update("t_hero", {"level": level}, [("uid", "=", uid)])


def _msgs(sent: list[tuple[str, object]]) -> list[dict[str, object]]:
    return [p for name, p in sent if name == chat.PUSH_MSG and isinstance(p, dict)]


def test_word_filter_replace() -> None:
    f = WordFilter(["bad", "badword", "ugly"])
    assert f.replace("a badword, ugly bad day") == "a *******, **** *** day"
    assert f.replace("nothing here") == "nothing here"


async def test_world_chat_reaches_everyone(world: World) -> None:
    a, b = await _character(world, 8101, name="Alice"), await _character(world, 8102, name="Bob")
    sent_a, sent_b = _pushes(a), _pushes(b)
    a_uid = a.uid or 0
    assert await call(a, "chat.sendWorld", "hello") is None  # level 1: refused silently
    _level(world, a_uid, 15)
    assert await call(a, "chat.sendWorld", "hello 198game") is True
    await asyncio.sleep(0)
    (mine,), (theirs,) = _msgs(sent_a), _msgs(sent_b)
    assert mine == theirs
    assert mine["channel"] == chat.WORLD and mine["sender_uid"] == a_uid and mine["sender_uname"] == "Alice"
    assert mine["message_text"] == "hello *******"  # "198game" is in the sensitive-word list
    await call(a, "chat.sendWorld", "198game", True)  # ignoreFilter
    await asyncio.sleep(0)
    assert _msgs(sent_b)[-1]["message_text"] == "198game"

    world.database.update("t_user", {"ban_chat_time": int(time.time()) + 60}, [("uid", "=", a_uid)])
    assert await call(a, "chat.sendWorld", "muted") is None
    assert len(_msgs(sent_b)) == 2


async def test_town_and_group_channels(world: World) -> None:
    a, b = await _character(world, 8111, name="Ann"), await _character(world, 8112, name="Ben")
    sent_b = _pushes(b)
    a.values[city.SESSION_TOWN], b.values[city.SESSION_TOWN] = 1, 2
    assert await call(a, "chat.sendTown", "hi town") is True
    await asyncio.sleep(0)
    assert _msgs(sent_b) == []
    b.values[city.SESSION_TOWN] = 1
    await call(a, "chat.sendTown", "hi town")
    await asyncio.sleep(0)
    assert _msgs(sent_b)[-1]["channel"] == chat.TOWN

    with pytest.raises(RpcError):
        await call(a, "chat.sendGroup", "no camp")
    world.database.update("t_user", {"group_id": 1}, [("uid", "in", [a.uid, b.uid])])
    await call(a, "chat.sendGroup", "camp")
    await asyncio.sleep(0)
    assert _msgs(sent_b)[-1]["channel"] == chat.GROUP
    with pytest.raises(RpcError):
        await call(a, "chat.sendGuild", "no guild")


async def test_personal(world: World) -> None:
    a, b = await _character(world, 8121, name="Cid"), await _character(world, 8122, name="Dan")
    sent_b = _pushes(b)
    a_uid, b_uid = a.uid or 0, b.uid or 0
    assert await call(a, "chat.sendPersonal", b_uid, "psst") is None  # below level 15
    _level(world, a_uid, 20)
    assert (await call(a, "chat.sendPersonal", a_uid, "me"))["error_code"] == chat.INVALID_REQUEST
    answer = await call(a, "chat.sendPersonal", b_uid, "psst")
    assert answer == {"error_code": chat.OK, "message": "psst", "utid": 2}
    await asyncio.sleep(0)
    assert _msgs(sent_b)[-1]["channel"] == chat.PERSONAL
    world.sessions.discard(b)
    assert (await call(a, "chat.sendPersonal", b_uid, "gone"))["error_code"] == chat.USER_OFFLINE


async def test_loudspeaker(world: World) -> None:
    a = await _character(world, 8131, name="Eve")
    sent = _pushes(a)
    uid = a.uid or 0
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    assert await call(a, "chat.sendBroadCast", "news", 1) == {}
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - 50
    assert [m["channel"] for m in _msgs(sent)] == [chat.HORN, chat.WORLD]
    assert await call(a, "chat.sendBroadCast", "news", 2) == "noItem"
    assert await call(a, "chat.sendBroadCast", "news", 3) == "err"
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(129101, 1)
    the_bag.update()
    grids = await call(a, "chat.sendBroadCast", "news", 2)
    assert len(grids) == 1
    assert bag.Bag(world, uid).item_num_by_template(129101) == 0


async def test_item_info(world: World) -> None:
    a = await _character(world, 8141)
    (item_id,) = item.add(world, 129101, 1)
    info = await call(a, "itemInfo.getItemInfo", item_id)
    assert info["item_id"] == item_id and info["item_template_id"] == 129101
    assert await call(a, "itemInfo.getItemInfo", 999999999) == {}
