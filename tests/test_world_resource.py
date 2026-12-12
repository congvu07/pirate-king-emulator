"""Guild resource battles (``modules/world_resource.py``)."""

from __future__ import annotations

import asyncio
import time

import pytest
from test_gameplay import _pushes
from test_guild import _belly, _ready
from test_harbor_bots import _set_level
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import guild, user
from pirate_king_server.modules import world_resource as wr
from pirate_king_server.world import World

MINE = 100001


def test_schedule() -> None:
    now = time.time()
    start = wr.signup_start(now)
    # Fixed 48-hour steps from 20:00 of the opening day (as rpcfw and the client count; daylight saving moves it).
    assert start <= now < start + wr.BATTLE_INTERVAL and (start - wr.first_battle_end()) % wr.BATTLE_INTERVAL == 0
    assert wr.in_signup(start + 10) and not wr.in_signup(wr.signup_end(now) + 10)
    first, second = wr.fight_window(now, 0), wr.fight_window(now, 1)
    assert first[0] == start + 169200 and first[1] - first[0] == 600  # the client's fight1StartTime
    assert second[0] == start + 170400
    assert wr.current_fight(first[0] + 1) == 0 and wr.current_fight(second[1] + 1) == -1


async def test_signup_battle_and_hold(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 9901, "Whitebeard")
    uid = s.uid or 0
    _set_level(world, uid, 60)
    start = wr.signup_start(time.time())
    clock = {"now": float(start + 100)}
    monkeypatch.setattr(wr.time, "time", lambda: clock["now"])
    guild_id = (await call(s, "guild.create", "Moby", "hi", "news"))["guildId"]
    assert (await call(s, "worldResource.signup", MINE))["error_code"] == wr.ERR_INVALID  # guild level 1
    world.database.update(guild.TABLE, {"guild_level": 30}, [("guild_id", "=", guild_id)])
    assert (await call(s, "worldResource.signup", MINE))["error_code"] == wr.ERR_OK
    assert (await call(s, "worldResource.signup", MINE))["error_code"] == wr.ERR_ALREADY_SIGNUP
    assert (await call(s, "worldResource.signup", MINE + 1))["error_code"] == wr.ERR_ALREADY_SIGNUP_OTHER
    listed = await call(s, "worldResource.worldResourceSignupList", MINE)
    assert [g["guild_id"] for g in listed] == [guild_id]
    infos = await call(s, "worldResource.guildworldResourceInfos")
    assert infos == {"world_resources": {}, "signup_list": [{"resource_id": MINE}]}

    # The signup ends: the guild gets the first battle, against the guards.
    clock["now"] = wr.signup_end(start) + 10.0
    wr.run_due(world, clock["now"])
    attacks = await call(s, "worldResource.worldResourceAttackList")
    assert attacks[MINE] == [{"attack": wr._guild_info(world, guild_id), "defend": [], "replay": 0, "win": 0}]
    assert await call(s, "worldResource.enter", MINE) == "not_found"  # no battle yet

    clock["now"] = wr.fight_window(start + 10, 0)[0] + 5.0
    scene = await call(s, "worldResource.enter", MINE)
    assert scene["attacker"]["guildInfo"]["guild_id"] == guild_id
    assert scene["attacker"]["members"][0]["uid"] == uid
    assert scene["defender"]["guildInfo"]["guild_id"] == 0 and len(scene["defender"]["members"]) == 15
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    assert await call(s, "guild.inspire", 1) in ("ok", "no_inspire")
    assert await call(s, "guild.inspire", 1) == "cdtime"
    assert await call(s, "guild.openFlag") == "ok"
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - 5 - 50
    found = wr._scene_of(s)
    assert found is not None and len(found.members[uid].flags) == 1
    assert await call(s, "gb.vote", guild_id, True) == "ok"
    assert await call(s, "gb.vote", guild_id, False) == "voted"
    assert await call(s, "gb.chanllenge") == "ok" and len(found.challenges) == 1
    assert await call(s, "gb.chanllenge") == "cdTime"

    # The battle's 10 minutes end: the scene fights the guards and sees the replay.
    sent = _pushes(s)
    clock["now"] = found.end + 1.0
    wr.run_due(world, clock["now"])
    await asyncio.sleep(0)
    assert found.over
    over = [p for n, p in sent if n == wr.PUSH_UPDATE and p[1] == wr.UP_BATTLE_OVER]
    assert over and over[0][2]["battle"]
    row = wr._attacks(world, start, wr.signup_end(start), MINE)[0]
    assert row["battle_replay"] > 0
    won = bool(row["win"])
    assert wr._row(world, MINE)["cur_guild_id"] == (guild_id if won else 0)

    # 20:00: the winner holds the mine.
    clock["now"] = wr.battle_end_time(start + 10) - 10.0
    wr.run_due(world, clock["now"])
    assert wr.occupy_guild(world, MINE) == (guild_id if won else 0)


async def test_daily_belly_and_giveup(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _ready(world, 9902, "Marco")
    uid = s.uid or 0
    start = wr.signup_start(time.time())
    clock = {"now": float(start + 100)}
    monkeypatch.setattr(wr.time, "time", lambda: clock["now"])
    guild_id = (await call(s, "guild.create", "Fenix", "hi", "news"))["guildId"]
    world.database.update(guild.TABLE, {"guild_level": 5}, [("guild_id", "=", guild_id)])
    wr._ensure_rows(world)
    wr._set_occupy(world, MINE, guild_id)
    belly = _belly(world, uid)
    wr.reward(world, MINE)
    bonus = guild._guild(world, guild_id)["resource_level"] * guild.BUFFER_PER_LEVEL / wr.MODULUS
    expected = round(2100 * user.master_level(world, uid) * 1.35 * (1 + bonus))  # the president's coefficient
    assert _belly(world, uid) == belly + expected
    mails = world.database.select("t_mail", ["reciever_uid"], [("template_id", "=", wr.MAIL_AWARD)])
    assert [int(m["reciever_uid"]) for m in mails] == [uid]
    assert (await call(s, "worldResource.worldResourceInfos"))[MINE]["guild_id"] == guild_id
    assert (await call(s, "worldResource.signup", MINE))["error_code"] == wr.ERR_HAS_RESOURCE
    assert await call(s, "worldResource.giveup", MINE) is True
    assert wr.occupy_guild(world, MINE) == 0
