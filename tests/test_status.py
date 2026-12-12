"""The calls the client makes right after login all get an answer (a missing one leaves parts of the screen empty)."""

from __future__ import annotations

from typing import Any

from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.world import World

#: Seen from the real client after creating a character, with the answer a new character gets.
LOGIN_CALLS: list[tuple[str, tuple[Any, ...], Any]] = [
    ("achievements.getKeepOnlineAchievements", (), 1800),  # seconds until the first online-time achievement
    ("achievements.getLastOnlineAchievements", (), 36000),  # ten hours in all
    ("achievements.getNameList", (), []),
    ("achievements.getAchievementPoints", (), 0),
    ("achievements.getShowAchievements", (), []),
    ("achievements.getAchievementsByIDs", ([1, 2],), []),
    ("achievements.getLatestAchievements", (5,), []),
    ("achievements.getAchievementsPointsByType", (), {}),
    ("payback.getCurAvailablePayBackIds", (), {}),
    ("mergeserver.getIsCompensation", (), 1),
    ("mergeserver.getMergerServerTimes", (), "err"),
    ("user.getArrConfig", (), []),
    ("user.getVaConfig", (), []),
    ("user.getCanRecruitHeroNum", (), 1000),
    ("user.setMute", (1,), "ok"),
    ("sciTech.getCdEndTime", (), "err"),
    ("gm.getInfoBeforeExit", (), []),
    ("port.selfResourceInfo", (), []),
    ("dress.getDressRommInfo", (), {"cur_collect_id": 0, "collect_ids": [], "info": []}),
    ("copet.getUserPetCollectionInfo", (), None),
    ("worldpeak.getUserPeakInfo", (), None),
    ("hero.getConvertHeroes", (), []),
    ("arena.hasReward", (), 0),
    ("arena.getDefeatedNotice", (), []),
    ("festival.getFeedbackUserInfo", (), []),
    ("growupplan.getInfo", (), -1),
    ("reward.getGiftInfo", (), []),
    ("taskfight.getInfo", (), []),
    ("retrieve.getInfo", (), []),
    ("mail.getNoReadMailCount", (), 0),
    ("ride.getInfo", (), {"cur_ride": 0, "is_show": 1, "ridids": [1, 2, 3]}),
    ("weekcard.getInfo", (), {"left": 0, "buytime": 0, "isbuyed": False, "isrewarded": False, "sum_gold": 0}),
]


async def test_login_calls_answer(world: World) -> None:
    s = await _character(world, 7601)
    for method, args, expected in LOGIN_CALLS:
        assert await call(s, method, *args) == expected, method
    # Calls whose answer is a stored row: created on first use, the same the second time.
    lock = await call(s, "propertylock.getStatus")
    assert lock["status"] == 0 and lock["failures_password"] == 0
    # rpcfw: the new row comes back as stored; the next call starts the day's failure count.
    assert (await call(s, "propertylock.getStatus"))["failures_time"] > 0
    for method in ("guildskill.getAllGuildTechLv", "copet.getUserPetInfo",
                   "charity.getCharityInfo", "worldwar.getUserWorldWarInfo", "reward.getHolidaysInfo",
                   "reward.getSignInfo", "reward.getRewardGoldInfo"):
        first = await call(s, method)
        assert first == await call(s, method), method
    haki = await call(s, "haki.gethakiInfo")
    assert haki["bellyTimes"] == 20 and haki["va_hakiInfo"]["arenaId"] == 1
    decoration = await call(s, "horsedecoration.getInfo")
    assert decoration["resource"] == 0 and decoration["va_info"]["suitposition"][6] == {"itemid": 0, "level": 0}
    pets = await call(s, "copet.getUserPetInfo")
    assert pets["pet_slots"] == 12 and pets["cd_status"] == "F" and pets["va_pet_info"] == {}
    assert (await call(s, "reward.getRewardGoldInfo"))["ret"] == "ok"
    assert (await call(s, "worldwar.getUserWorldWarInfo"))["session"] == 3  # the last war held (2022)
    assert await call(s, "user.getSettings") == {"mute": 1, "visible_type": (await call(s, "user.getSettings"))[
        "visible_type"]}



async def test_world_map(world: World) -> None:
    """``map.mapInfo``: refused until the map opens (switch 5), then the towns the character may enter."""
    import pytest

    from pirate_king_server.modules import map as world_map
    from pirate_king_server.modules import switch
    from pirate_king_server.rpc import RpcError

    s = await _character(world, 7602)
    assert s.uid is not None
    with pytest.raises(RpcError):
        world_map.map_info(s)
    switch.open_switches(world, s.uid, [world_map.SWITCH_WORLD_MAP])
    info = await call(s, "map.mapInfo")
    assert info == {"port_id": 0, "move_cd": 0, "enter_town_list": [1], "world_resource_infos": {}, "port_infos": []}


async def test_guild_skill_levels_sent_once(world: World) -> None:
    """A stored row's levels come back with string keys; each skill must still be sent once, under its id."""
    s = await _character(world, 7602)
    await call(s, "guildskill.getAllGuildTechLv")
    sid = next(iter(world.table("GUILDBOSS_SKILL")))
    world.database.update("t_guild_skill", {"va_level": {str(sid): 3}}, [("uid", "=", s.uid)])
    levels = (await call(s, "guildskill.getAllGuildTechLv"))["level"]
    assert levels[int(sid)] == 3 and str(sid) not in levels
