"""Achievements and titles (``modules/achievements.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import achievements as ach
from pirate_king_server.modules import user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def _first(world: World, kind: int) -> int:
    return ach._of_kind(world, kind)[0]


async def test_simple_and_record_kinds(world: World) -> None:
    s = await _character(world, 8601)
    uid = s.uid or 0
    level_5 = _first(world, ach.LEVEL)
    target = ach._condition(world, level_5, 0)
    assert ach.notify(world, uid, ach.LEVEL, target - 1) == []
    assert level_5 in ach.notify(world, uid, ach.LEVEL, target)
    assert ("achievements.getNewAchievement", [level_5]) in s.values["push.pending"]  # sent after the answer
    assert ach.notify(world, uid, ach.LEVEL, target) == []  # once
    rows = await call(s, "achievements.getAchievementsByIDs", [level_5])
    assert rows[0]["is_get"] == 1 and rows[0]["get_time"] > 0

    # A running total: daily tasks done.
    first = _first(world, ach.DAY_TASK_COUNT_ALL)
    need = ach._condition(world, first, 0)
    for _ in range(need - 1):
        ach.notify(world, uid, ach.DAY_TASK_COUNT_ALL, 1)
    assert not ach.Achievements(world, uid).got(first)
    assert ach.Achievements(world, uid).rows[first]["va_a_info"] == [need - 1]
    ach.notify(world, uid, ach.DAY_TASK_COUNT_ALL, 1)
    assert ach.Achievements(world, uid).got(first)

    points = await call(s, "achievements.getAchievementPoints")
    assert points == ach.points_of(world, uid) > 0
    assert int(user.get_fields(world, uid, ["achieve_point"])["achieve_point"]) == points
    by_type = await call(s, "achievements.getAchievementsPointsByType")
    assert sum(by_type.values()) == points
    latest = await call(s, "achievements.getLatestAchievements", 50)
    assert {r["achieve_id"] for r in latest} >= {level_5, first}


async def test_levelling_up_reports(world: World) -> None:
    s = await _character(world, 8602)
    uid = s.uid or 0
    from pirate_king_server.modules import hero

    master = hero.master_row(world, uid)
    hero.add_exp(world, master, 10_000_000, 1)
    assert int(hero.master_row(world, uid)["level"]) > 1
    assert ach.Achievements(world, uid).got(_first(world, ach.LEVEL))


async def test_titles_and_showing(world: World) -> None:
    s = await _character(world, 8603)
    uid = s.uid or 0
    titled = next(a for a in world.table("ACHIEVE") if int(world.table("ACHIEVE")[a]["title"] or 0))
    title_id = int(world.table("ACHIEVE")[titled]["title"])
    ach.Achievements(world, uid).earn(titled)
    names = await call(s, "achievements.getNameList")
    assert [n["title_id"] for n in names] == [title_id]
    assert await call(s, "achievements.setShowName", title_id) == "ok"
    assert (await call(s, "user.getUser"))["title"] == title_id
    assert ach.shown_title(world, uid) == title_id
    assert await call(s, "achievements.setShowName", 1) == "err"  # not owned; the shown one is hidden first
    assert ach.shown_title(world, uid) == 0
    await call(s, "achievements.setShowName", title_id)
    assert await call(s, "achievements.delShowName") == "ok"
    assert ach.shown_title(world, uid) == 0

    assert await call(s, "achievements.setShowAchievements", titled) == "ok"
    assert [r["achieve_id"] for r in await call(s, "achievements.getShowAchievements")] == [titled]
    assert ach.show_ids(world, uid) == [{"achieve_id": titled}]
    assert await call(s, "achievements.delShowAchievements", titled) == "ok"
    with pytest.raises(RpcError):
        await call(s, "achievements.setShowAchievements", 999999)


async def test_title_item(world: World) -> None:
    """Item 70129 (``use_title`` 34): using it gives the title, not shown."""
    from pirate_king_server.modules import bag

    s = await _character(world, 8606)
    uid = s.uid or 0
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(70129, 1)
    the_bag.update()
    gid, iid = next((g, i) for g, i in the_bag.bags[bag.USER].items()
                    if (r := bag.item.get(world, i)) is not None and int(r["item_template_id"]) == 70129)
    assert (await call(s, "bag.useItem", gid, iid, 1))["use_success"] is True
    assert [n["title_id"] for n in await call(s, "achievements.getNameList")] == [34]
    assert ach.shown_title(world, uid) == 0
    assert await call(s, "achievements.setShowName", 34) == "ok"


async def test_salary_and_prizes(world: World) -> None:
    s = await _character(world, 8604)
    uid = s.uid or 0
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    pay = ach.salary_belly(world, uid)
    assert await call(s, "achievements.fetchSalary") == "ok"
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) >= belly + pay
    assert await call(s, "achievements.fetchSalary") == "err"  # once a day
    assert ach.bounty(world, uid)["point"] == ach.points_of(world, uid) * ach.BOUNTY_PER
    assert await call(s, "achievements.getPrizeStatus") == "err"
    assert await call(s, "achievements.fetchPrize", 1) == "err"


async def test_online_time(world: World) -> None:
    s = await _character(world, 8605)
    uid = s.uid or 0
    assert await call(s, "achievements.getKeepOnlineAchievements") == 1800
    s.values["global.login_time"] -= 1800
    earned = await call(s, "achievements.getKeepOnlineAchievements")
    assert earned == [_first(world, ach.KEEP_ONLINE_TIME)]
    world.database.update(user.TABLE, {"online_accum_time": 36000}, [("uid", "=", uid)])
    assert _first(world, ach.TOTAL_ONLINE_TIME) in await call(s, "achievements.getLastOnlineAchievements")


async def test_notified_by_other_modules(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from pirate_king_server.modules import bag, item

    s = await _character(world, 8611)
    uid = s.uid or 0
    seen: list[tuple[int, int]] = []
    real = ach.notify

    def notify(w: World, u: int, kind: int, v1: int, v2: int = 1) -> list[int]:
        seen.append((kind, int(v1)))
        return real(w, u, kind, v1, v2)

    monkeypatch.setattr(ach, "notify", notify)
    user.add_resource(world, uid, "gold_num", 1000)
    grids = len(bag.Bag(world, uid).bags[bag.USER])
    assert await call(s, "bag.openGrid", 1) is True
    assert (ach.BAG_GRID_NUM, grids + 1) in seen
    arm = next(int(t) for t in world.table("ITEMS") if item.item_type(world, int(t)) == item.ARM)
    the_bag = bag.get_bag(s)
    the_bag.add_items(item.add(world, arm, 1, uid))
    the_bag.update()
    assert any(kind == ach.ITEM_COLOR for kind, _v in seen)
