"""Towns: entering, walking, seeing each other, NPCs, moving to a new town (skipped without the extracted server)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from test_gameplay import _character, _pushes
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import city, task
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World


def _of(sent: list[tuple[str, Any]], name: str) -> list[Any]:
    return [payload for n, payload in sent if n == name]


async def _settle() -> None:
    """Let the pushes to other connections (sent as tasks) go out."""
    await asyncio.sleep(0)


async def test_two_players_see_each_other(world: World) -> None:
    a = await _character(world, 40001, 2, "Luffy")
    b = await _character(world, 40002, 1, "Nami")
    sent_a, sent_b = _pushes(a), _pushes(b)

    await call(a, "city.enterTown", 1, 10, 19)
    (first,) = _of(sent_a, city.ADD_PLAYER)
    npcs = {e["uid"] for e in first}
    assert {8, 9, 12}.issubset(npcs) and all(uid < 10000 for uid in npcs)  # only NPCs: the town was empty
    assert all(e["pid"] == 0 for e in first)

    await call(b, "city.enterTown", 1, 12, 20)
    await _settle()
    (b_view,) = _of(sent_b, city.ADD_PLAYER)
    (seen_a,) = [e for e in b_view if e["uid"] == a.uid]
    assert (seen_a["x"], seen_a["y"]) == (10, 19)
    assert seen_a["extra"]["name"] == "Luffy" and seen_a["extra"]["tid"] == 2 and "rideid" in seen_a["extra"]
    (_, a_news) = _of(sent_a, city.ADD_PLAYER)
    assert [e["uid"] for e in a_news] == [b.uid] and a_news[0]["extra"]["name"] == "Nami"

    path = [city.combine_xy(11, 19), city.combine_xy(12, 19)]
    await call(a, "town.move", 0, path)
    await _settle()
    assert _of(sent_b, city.MOVE) == [[a.uid, 0, path]]
    assert _of(sent_a, city.MOVE) == []  # the walker is not told about its own steps
    assert city.position(a) == (1, 12, 19)

    with pytest.raises(RpcError):
        await call(a, "town.move", 0, [city.combine_xy(500, 500)])  # outside the town

    await call(b, "city.leaveTown")
    await _settle()
    assert _of(sent_a, city.DEL_PLAYER) == [[{"uid": b.uid, "pid": 0}]]
    assert b.uid not in world.towns[1]
    assert await call(b, "city.checkEnter", 1) is True
    assert await call(a, "city.checkEnter", 1) is False


async def test_visible_count_limits_who_is_shown(world: World) -> None:
    a = await _character(world, 40003, 2, "Zoro")
    b = await _character(world, 40004, 3, "Usopp")
    assert await call(b, "user.setVisibleCount", 0) == "ok"
    assert (await call(b, "user.getSettings"))["visible_type"] == 0
    sent_b = _pushes(b)
    await call(a, "city.enterTown", 1, 10, 19)
    await call(b, "city.enterTown", 1, 10, 19)
    (b_view,) = _of(sent_b, city.ADD_PLAYER)
    assert all(e["uid"] < 10000 for e in b_view)  # NPCs still, but no players


async def test_moving_to_a_new_town(world: World) -> None:
    s = await _character(world, 40005)
    uid = s.uid or 0
    assert await call(s, "city.enterTownList") == [1]
    with pytest.raises(RpcError):
        await call(s, "city.enterTown", 2, 10, 15)  # not moved in yet
    # Windmill Village needs its main-story quest taken first.
    req = world.table("TOWN")[2]["town_enter_req"]
    assert await call(s, "city.moveInTown", 2) == {"movein_success": False}
    book = task.QuestBook(world, uid)
    quest = int(req["town_enter_req_accept_task_id"])
    book._take(quest, book.unaccept.pop(quest, None) or book.can_accept.pop(quest))
    result = await call(s, "city.moveInTown", 2)
    assert result["movein_success"] is True and result["belly"] > 0
    assert await call(s, "city.enterTownList") == [2, 1]
    assert await call(s, "port.getPort") == 7  # the ship moors in Windmill Village's harbour
    await call(s, "city.enterTown", 2, 10, 15)
    assert city.position(s) == (2, 10, 15)


async def test_logoff_saves_the_position(world: World) -> None:
    s = await _character(world, 40006)
    await call(s, "city.enterTown", 1, 10, 19)
    await call(s, "town.move", 0, [city.combine_xy(30, 15)])
    _close(s)
    row = world.database.select_one("t_user", ["last_town_id", "last_xy", "status"], [("uid", "=", s.uid)])
    assert row is not None and row["last_town_id"] == 1 and city.split_xy(row["last_xy"]) == (30, 15)
    assert not world.towns.get(1)


def _close(s: Session) -> None:
    for listener in s.on_close:
        listener(s)
