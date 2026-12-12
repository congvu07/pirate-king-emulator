"""Talks (``modules/talks.py``) and quests that wait on talks, items, levels and prestige."""

from __future__ import annotations

from typing import Any

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, hero, switch, talks, task, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def _quest_status(world: World, uid: int, task_id: int) -> int:
    row = world.database.select_one(task.TABLE, ["status"], [("uid", "=", uid), ("taskId", "=", task_id),
                                                             ("status", "!=", task.Status.DELETE)])
    assert row is not None
    return int(row["status"])


async def test_closed_until_the_switch(world: World) -> None:
    s = await _character(world, 9201)
    with pytest.raises(RpcError):
        await call(s, "talks.getUserTalksInfo")


async def test_talk_rewards_and_quest(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 9202)
    uid = s.uid or 0
    switch.open_switches(world, uid, [talks.SWITCH_NPC_CHAT])
    info = await call(s, "talks.getUserTalksInfo")
    assert list(info["va_talks_info"]["talk_win"]) == [1] and info["talk_times"] == 0

    # Quest 1012 asks for one talk.
    book = task.QuestBook(world, uid)
    book.take_reward_tasks([1012])
    assert _quest_status(world, uid, 1012) == task.Status.ACCEPT

    monkeypatch.setattr(talks, "_roll", lambda: talks.LITTLE_WHITE_PERCENT)  # normal events only
    prestige = int(user.get_fields(world, uid, ["prestige_num"])["prestige_num"])
    event = world.table("TALKS_EVENT")[info["va_talks_info"]["talk_win"][1]]
    got = await call(s, "talks.startTalks", 1)
    assert got["id"] in world.table("TALKS_EVENT")
    assert int(user.get_fields(world, uid, ["prestige_num"])["prestige_num"]) == prestige + int(event["prestige"])
    assert talks.load(world, uid)["talk_times"] == 1
    assert _quest_status(world, uid, 1012) == task.Status.CAN_SUBMIT

    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    await call(s, "talks.refresh", 1)
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - talks.REFRESH_GOLD
    with pytest.raises(RpcError):
        await call(s, "talks.refresh", 2)  # one window below level 40

    for _ in range(3):
        await call(s, "talks.startTalks", 1)
    with pytest.raises(RpcError):  # 4 a day below level 40
        await call(s, "talks.startTalks", 1)


def test_talks_a_day() -> None:
    assert [talks.talks_a_day(lv) for lv in (1, 39, 40, 59, 60, 100)] == [4, 4, 5, 5, 6, 6]


async def test_windows_open_with_levels(world: World) -> None:
    s = await _character(world, 9203)
    uid = s.uid or 0
    switch.open_switches(world, uid, [talks.SWITCH_NPC_CHAT])
    assert talks.open_window(world, uid, 39) is None
    assert talks.open_window(world, uid, 40) is not None
    assert talks.open_window(world, uid, 41) is None
    assert len(talks.load(world, uid)["va_talks_info"]["talk_win"]) == 2


async def test_quest_checks_follow_bag_level_and_prestige(world: World) -> None:
    """A quest waiting on items is re-checked when the bag changes, without reloading the quest book."""
    s = await _character(world, 9204)
    uid = s.uid or 0
    tasks = world.table("TASKS")
    task_id = next(t for t, q in tasks.items() if int(q["taskType"]) == task.CompleteType.ITEM
                   and len(q["complete"]) == 1 and int(next(iter(q["complete"]))) < 100000)
    template_id, count = next(iter(tasks[task_id]["complete"].items()))
    book = task.QuestBook(world, uid)
    book.can_accept[task_id] = {"taskId": task_id, "completeNum": 0}
    book.take(task_id)
    assert _quest_status(world, uid, task_id) == task.Status.ACCEPT

    s.values.pop("task.buf", None)
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(int(template_id), int(count))
    the_bag.update()
    buf: Any = s.values["task.buf"]
    assert buf["check_accept"]
    task.task_update_hook(s)
    assert _quest_status(world, uid, task_id) == task.Status.CAN_SUBMIT

    s.values.pop("task.buf", None)
    user.add_resource(world, uid, "prestige_num", 10)
    assert s.values["task.buf"]["check_can_accept"]
    s.values.pop("task.buf", None)
    master = hero.master_row(world, uid)
    hero.add_exp(world, master, 10**6, int(master["level"]))
    assert s.values["task.buf"]["check_can_accept"] and s.values["task.buf"]["check_accept"]
