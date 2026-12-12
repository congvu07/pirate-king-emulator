"""Guilds (``modules/guild.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import guild, switch, user
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World


async def _ready(world: World, pid: int, name: str) -> Session:
    s = await _character(world, pid, name=name)
    switch.open_switches(world, s.uid or 0, [guild.SWITCH_GUILD])
    world.database.update(user.TABLE, {"group_id": 1}, [("uid", "=", s.uid or 0)])  # a camp is needed
    return s


def _belly(world: World, uid: int) -> int:
    return int(user.get_fields(world, uid, ["belly_num"])["belly_num"])


async def test_closed_until_the_switch(world: World) -> None:
    s = await _character(world, 8801)
    with pytest.raises(RpcError):
        await call(s, "guild.getPersonalApplyList")


async def test_found_apply_and_join(world: World) -> None:
    boss, other = await _ready(world, 8802, "Shanks"), await _ready(world, 8803, "Benn")
    boss_uid, other_uid = boss.uid or 0, other.uid or 0
    assert await call(boss, "guild.getGuildAndMemberInfo") == {}
    belly = _belly(world, boss_uid)
    assert (await call(boss, "guild.create", "Red Ha", "hi", "news"))["err"] == "blank"
    created = await call(boss, "guild.create", "RedHat", "hi", "news")
    assert created["err"] == "ok" and created["cost"] == 10000 and _belly(world, boss_uid) == belly - 10000
    guild_id = created["guildId"]
    assert guild_id == 10000
    assert (await call(other, "guild.create", "RedHat", "x", "y"))["err"] == "used"

    info = await call(boss, "guild.getGuildAndMemberInfo")
    assert info["role_type"] == guild.ROLE_PRESIDENT and info["rank"] == 1 and info["official"] == 1
    assert info["name"] == "RedHat" and info["currMemberNum"] == 1 and info["maxMemberNum"] == 50
    assert info["va_guild_info"]["slogan"] == "hi" and "passwd" not in info["va_guild_info"]
    assert guild.login_info(world, boss_uid)["guildName"] == "RedHat"

    listed = await call(other, "guild.getWorldList", 0, 10)
    assert listed["count"] == 1 and listed["data"][0]["guild_id"] == guild_id
    assert await call(other, "guild.apply", guild_id) == "ok"
    assert [g["guild_id"] for g in await call(other, "guild.getPersonalApplyList")] == [guild_id]
    assert (await call(other, "guild.getWorldList", 0, 10))["count"] == 0  # applied ones are left out
    applies = await call(boss, "guild.getGuildApplyList", 0, 10)
    assert applies["count"] == 1 and applies["data"][0]["uid"] == other_uid
    with pytest.raises(RpcError):  # members cannot see the applications
        await call(other, "guild.getGuildApplyList", 0, 10)

    assert await call(boss, "guild.agree", other_uid) == "ok"
    assert guild.guild_id_of(world, other_uid) == guild_id
    assert int(user.get_fields(world, other_uid, ["guild_id"])["guild_id"]) == guild_id
    assert await call(other, "guild.getPersonalApplyList") == []
    members = await call(boss, "guild.getMemberList", 0, 10)
    assert members["count"] == 2 and {m["uid"] for m in members["data"]} == {boss_uid, other_uid}
    assert world.database.count("t_mail", [("reciever_uid", "=", other_uid), ("template_id", "=", 201)]) == 1

    # Officers.
    assert await call(boss, "guild.setVicePresident", other_uid) == "ok"
    assert guild.get_member(world, other_uid)["role_type"] == guild.ROLE_VICE_PRESIDENT  # type: ignore[index]
    with pytest.raises(RpcError):
        await call(other, "guild.setVicePresident", boss_uid)
    assert await call(boss, "guild.unsetVicePresident", other_uid) == "ok"
    assert await call(boss, "guild.transPresident", other_uid, "wrong") == "err_passwd"
    assert await call(boss, "guild.transPresident", other_uid, guild.DEFAULT_PASSWD) == "ok"
    assert guild._guild(world, guild_id)["president_uid"] == other_uid
    assert await call(other, "guild.kickMember", boss_uid) == "ok"
    assert guild.guild_id_of(world, boss_uid) == 0
    assert await call(other, "guild.dismiss", guild.DEFAULT_PASSWD) == "ok"
    assert (await call(other, "guild.getWorldList", 0, 10))["count"] == 0


async def test_donations_raise_the_tech(world: World) -> None:
    s = await _ready(world, 8804, "Mihawk")
    uid = s.uid or 0
    guild_id = (await call(s, "guild.create", "Hawks", "a", "b"))["guildId"]
    level = user.master_level(world, uid)
    assert await call(s, "guild.contributeBelly", level * 250 + 1) == "exceed"  # 250 a level a day
    # Raise the daily cap with a high level main hero.
    from pirate_king_server.modules import hero

    master = hero.master_row(world, uid)
    world.database.update("t_hero", {"level": 80}, [("hid", "=", master["hid"])])
    got = await call(s, "guild.contributeBelly", 5000)
    assert got == {"err": "ok", "prestige": 80}
    row = guild._guild(world, guild_id)
    assert row["guild_level"] == 2 and row["guild_data"] == 0  # EXP_TBL 10001: 5000 for level 2
    member = guild.get_member(world, uid)
    assert member is not None and member["contribute_data"] == 5000 and member["day_belly_num"] == 5000
    records = await call(s, "guild.getRecordList")
    assert records[0]["contribute_data"] == 5000 and records[0]["uname"] == "Mihawk"

    await call(s, "guild.setDefaultTech", guild.TECH_EXP)
    await call(s, "guild.contributeBelly", 2000)
    assert guild._guild(world, guild_id)["exp_level"] == 2
    assert await call(s, "guild.getBuffer") == {"battleExpAddition": 50, "battleExperienceAddition": 25,
                                                "resourceAddition": 25}

    got = await call(s, "guild.contributeGold", 10)
    assert got == {"err": "ok", "prestige": 200}
    assert await call(s, "guild.contributeGold", 10) == {"err": "exceed"}  # once a day
    assert guild._guild(world, guild_id)["reward_point"] == 0  # 10 // 20


async def test_texts_emblems_and_places(world: World) -> None:
    s = await _ready(world, 8805, "Buggy")
    uid = s.uid or 0
    guild_id = (await call(s, "guild.create", "Clowns", "a", "b"))["guildId"]
    assert await call(s, "guild.updateSlogan", "new slogan") == {"err": "ok", "slogan": "new slogan"}
    assert await call(s, "guild.updatePost", "notice") == {"err": "ok", "post": "notice"}
    with pytest.raises(RpcError):  # emblem 2 needs guild level 10
        await call(s, "guild.setEmblem", 2)
    assert await call(s, "guild.setEmblem", 1) == "ok"
    gold_emblem = next(i for i, e in world.table("EMBLEM").items() if int(e["type"]) == guild.EMBLEM_GOLD)
    assert await call(s, "guild.buyEmblem", gold_emblem) == "lack_reward_point"
    world.database.update(guild.TABLE, {"reward_point": 100000}, [("guild_id", "=", guild_id)])
    assert await call(s, "guild.buyEmblem", gold_emblem) == "ok"
    assert await call(s, "guild.setEmblem", gold_emblem) == "ok"
    assert guild.login_info(world, uid)["emblemId"] == gold_emblem
    assert await call(s, "guild.upgradeBanquet") == "banquet_full"  # not above the guild level
    with pytest.raises(RpcError):
        await call(s, "guild.buyMemberNum", 100)
    assert await call(s, "guild.buyMemberNum", 500) == "ok"
    assert (await call(s, "guild.getGuildInfo"))["maxMemberNum"] == 60
    assert await call(s, "guild.modifyPasswd", guild.DEFAULT_PASSWD, "secret") is True
    assert await call(s, "guild.dismiss", guild.DEFAULT_PASSWD) == "err_passwd"
    assert await call(s, "guild.dismiss", "secret") == "ok"
    assert (await call(s, "guild.getGuildByName", "Clo", 0, 10))["count"] == 0


async def test_club(world: World) -> None:
    from test_gameplay import _pushes

    from pirate_king_server.modules import city

    s = await _ready(world, 8806, "Kuma")
    guild_id = (await call(s, "guild.create", "Paw", "a", "b"))["guildId"]
    sent = _pushes(s)
    got = await call(s, "guild.enterClub", 10, 10)
    assert got == {"last_banquet_time": 0, "experience": 0, "user_banquet_time": 0}
    assert city.current_town(s) == guild_id
    npcs = next(p for n, p in sent if n == city.ADD_PLAYER)
    president = next(n for n in npcs if n["uid"] == city.GUILD_NPC_ID)
    assert president["extra"]["name"] == "Kuma"
    with pytest.raises(RpcError):  # already somewhere
        await call(s, "guild.enterClub", 10, 10)
    await call(s, "guild.leaveClub")
    assert city.current_town(s) == 0


async def test_banquet(world: World) -> None:
    import time

    from pirate_king_server.util import is_same_day

    host, absent = await _ready(world, 8811, "Host"), await _ready(world, 8812, "Away")
    guild_id = (await call(host, "guild.create", "Feast", "a", "b"))["guildId"]
    guild._add_member(world, absent.uid or 0, guild_id, guild.ROLE_NONE)
    start = int(time.time()) + 700
    if not is_same_day(start):
        pytest.skip("too close to midnight")
    with pytest.raises(RpcError):  # too soon
        await call(host, "guild.holdBanquet", int(time.time()) + 60)
    assert await call(host, "guild.holdBanquet", start) == "ok"
    assert await call(host, "guild.holdBanquet", start) == "hold"

    now = int(time.time())
    guild._update_guild(world, guild_id, {"last_banquet_time": now - 10})  # running
    await call(host, "guild.enterClub", 10, 10)
    exp = int(user.get_fields(world, host.uid or 0, ["experience_num"])["experience_num"])
    got = await call(host, "guild.refreshBanquet")
    assert got["err"] == "ok" and got["experience"] == 25
    assert int(user.get_fields(world, host.uid or 0, ["experience_num"])["experience_num"]) == exp + 25
    with pytest.raises(RpcError):  # every 10 s
        await call(host, "guild.refreshBanquet")

    guild.final_reward(world, guild_id, now - 10)
    def mails(uid: int) -> set[int]:
        return {r["template_id"] for r in world.database.select("t_mail", ["template_id"], [("reciever_uid", "=", uid)])}
    assert guild.MAIL_BANQUET_JOINED in mails(host.uid or 0)
    assert guild.MAIL_BANQUET_ABSENT in mails(absent.uid or 0)
    guild.final_reward(world, guild_id, now - 10)  # once
    assert world.database.count("t_mail", [("reciever_uid", "=", absent.uid or 0),
                                           ("template_id", "=", guild.MAIL_BANQUET_ABSENT)]) == 1


async def test_chat_notices(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from pirate_king_server.modules import chat

    sent: list[tuple[str, int]] = []
    monkeypatch.setattr(chat, "send_filtered",
                        lambda w, sender, channel, kind, value, msg, *a, **k: sent.append((kind, msg["template_id"])))
    monkeypatch.setattr(chat, "send_system_to", lambda w, uids, msg: sent.append(("to", msg["template_id"])))
    boss, other = await _ready(world, 8821, "Buggy"), await _ready(world, 8822, "Alvida")
    await call(boss, "guild.create", "Clowns", "hi", "news")
    guild_id = guild.guild_id_of(world, boss.uid or 0)
    await call(other, "guild.apply", guild_id)
    await call(boss, "guild.agree", other.uid or 0)
    await call(boss, "guild.kickMember", other.uid or 0)
    assert sent == [("guild", guild.MSG_APPLY), ("guild", guild.MSG_APPLY_ACCEPT), ("to", guild.MSG_APPLY_ACCEPT_ME),
                    ("guild", guild.MSG_KICK_OUT), ("to", guild.MSG_ME_KICK_OUT)]
