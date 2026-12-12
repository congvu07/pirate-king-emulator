"""System chat announcements (``modules/chat_template.py``) and where ported modules send them."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest
from test_gameplay import _character
from test_user import pytestmark  # noqa: F401

from pirate_king_server.modules import achievements, boss, chat, chat_template, item
from pirate_king_server.world import World


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    """Every announcement, as (channel, message)."""
    out: list[tuple[str, Any]] = []
    monkeypatch.setattr(chat, "send_all", lambda world, sender, channel, msg, *a, **k: out.append((channel, msg)))
    monkeypatch.setattr(chat, "send_filtered",
                        lambda world, sender, channel, kind, value, msg, *a, **k: out.append((f"{kind}{value}", msg)))
    monkeypatch.setattr(chat, "send_system_to", lambda world, uids, msg: out.append((f"to{uids}", msg)))
    return out


def _template(world: World, quality: int) -> int:
    return next(int(t) for t in world.table("ITEMS")
                if int(item.attr(world, int(t), "item_quality") or 0) == quality
                and item.item_type(world, int(t)) != item.GOODWILL and item.stackable(world, int(t)) <= 1)


async def test_items_by_quality(world: World, sent: list[tuple[str, Any]]) -> None:
    s = await _character(world, 9701, name="Shiny")
    sent.clear()  # the login's own notices (the arena round)
    uid = s.uid or 0
    red = item.add(world, _template(world, chat_template.QUALITY_RED), 1, uid)
    purple = item.add(world, _template(world, chat_template.QUALITY_PURPLE), 1, uid)
    chat_template.items_gained(world, uid, red + purple)
    assert [(c, m["template_id"]) for c, m in sent] == [(f"to{[uid]}", 801), (chat.WORLD, 802)]  # no camp yet
    who = sent[0][1]["template_data"][0]
    assert who == {"uid": uid, "utid": who["utid"], "uname": "Shiny"}
    sent.clear()
    chat_template.items_gained(world, uid, item.add(world, _template(world, 1), 1, uid) if any(
        int(item.attr(world, int(t), "item_quality") or 0) == 1 for t in world.table("ITEMS")) else [])
    assert sent == []  # common items are not told


async def test_title_announced(world: World, sent: list[tuple[str, Any]]) -> None:
    s = await _character(world, 9702, name="Titled")
    sent.clear()  # the login's own notices (the arena round)
    titles = world.table("TITLE")
    loud = next(t for t, row in titles.items() if row.get("msg"))
    quiet = next(t for t, row in titles.items() if not row.get("msg"))
    achievements.add_title(world, s.uid or 0, int(quiet))
    assert sent == []
    achievements.add_title(world, s.uid or 0, int(loud))
    assert sent == [(chat.BROADCAST, {"template_id": chat_template.MSG_TITLE_GET,
                                      "template_data": [chat_template.user_info(world, s.uid or 0),
                                                        {"title_id": int(loud)}]})]


async def test_boss_notices(world: World, sent: list[tuple[str, Any]], monkeypatch: pytest.MonkeyPatch) -> None:
    boss_id = 15
    row = world.table("BOSS")[boss_id]
    monkeypatch.setitem(row, "activity_start_time", 0)
    monkeypatch.setitem(row, "activity_end_time", int(datetime(2030, 12, 31).timestamp()))
    start, _end = boss.window(world, boss_id, datetime(2026, 5, 1, 10).timestamp())
    boss.run_due(world, start - boss.BOSS_COMING_TIME + 1)
    assert [m["template_id"] for _c, m in sent] == [chat_template.MSG_BOSS_BEING_START,
                                                    chat_template.MSG_BOSS_BEING_START_BC]
    sent.clear()
    boss.run_due(world, start + 1)
    boss.run_due(world, start + 2)  # once
    assert [m["template_id"] for _c, m in sent] == [chat_template.MSG_BOSS_START, chat_template.MSG_BOSS_START_BC]
