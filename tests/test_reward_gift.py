"""The online-time gift (``modules/reward_gift.py``) and the moved event dates (``content/event_dates.py``)."""

from __future__ import annotations

import copy
import time

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.content import event_dates
from pirate_king_server.modules import reward_gift, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def test_dates_keep_their_format() -> None:
    assert event_dates.moved("20241210040000") == "20301231235959"
    assert event_dates.moved(20241210040000) == 20301231235959
    assert event_dates.moved("1727193600") == str(event_dates.END_TS)
    assert event_dates.moved("2024-09-25 10:00:00") == "2030-12-31 23:59:59"
    assert event_dates.to_time("2030-12-31 23:59:59") == event_dates.END_TS


def test_only_the_last_event_moves(world: World) -> None:
    signday = copy.deepcopy(world.table("REWARD_SIGNDAY"))
    event_dates.patcher()["REWARD_SIGNDAY"](signday)
    last = max(signday, key=lambda k: int(signday[k]["begin"]))
    assert int(signday[last]["end"]) == event_dates.END_TS
    assert all(int(e["end"]) < time.time() for k, e in signday.items() if k != last)
    spend = copy.deepcopy(world.table("SPEND_ACCUM"))
    event_dates.patcher()["SPEND_ACCUM"](spend)
    assert all(e["end_time"] == "2030-12-31 23:59:59" for e in spend.values())


async def test_online_gift_steps(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    gift = world.table("REWARD_GIFT")[1]
    monkeypatch.setitem(gift, "end", event_dates.END_TS)
    s = await _character(world, 9301)
    uid = s.uid or 0
    reward_gift.login(world, uid)
    [info] = await call(s, "reward.getGiftInfo")
    assert info["id"] == 1 and info["step"] == 1 and info["accumulate_time"] == 0

    with pytest.raises(RpcError):  # 60 s online needed
        await call(s, "reward.getGift", 1, 1)
    assert (await call(s, "reward.getGift", 1, 2))["ret"] == "step"
    assert (await call(s, "reward.getGift", 9, 1))["ret"] == "id_err"

    # an hour online, kept over a logoff
    world.database.update(reward_gift.TABLE, {"begin_time": int(time.time()) - 3600}, [("uid", "=", uid)])
    reward_gift.logoff(world, uid)
    [info] = await call(s, "reward.getGiftInfo")
    assert info["accumulate_time"] >= 3600
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    got = await call(s, "reward.getGift", 1, 1)
    assert got["ret"] == "ok" and got["reward"]
    [info] = await call(s, "reward.getGiftInfo")
    assert info["step"] == 2 and info["accumulate_time"] == 0
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) >= belly

    # the last step finishes the event
    last = max(gift["gift"])
    world.database.update(reward_gift.TABLE, {"step": last, "accumulate_time": 10**6}, [("uid", "=", uid)])
    assert (await call(s, "reward.getGift", 1, last))["ret"] == "ok"
    assert await call(s, "reward.getGiftInfo") == []


async def test_no_gift_when_ended(world: World) -> None:
    s = await _character(world, 9302)
    assert await call(s, "reward.getGiftInfo") == []  # the data's event ended in 2024
    assert (await call(s, "reward.getGift", 1, 1))["ret"] == "id_err"


async def test_festival_calls(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 9303)
    assert (await call(s, "festival.flopCards", 1))["ret"] == "noFestival"
    monkeypatch.setitem(world.table("JIERIHUODONG")[132], "festival_end_date", 20301231235959)
    assert await call(s, "festival.getFestivalUserInfo") == {"times": 0, "point": 0}  # card flipping off
    assert (await call(s, "festival.flopCards", 1))["ret"] == "noFestival"
    assert await call(s, "festival.getExchangePoint") == "noFestival"
    assert await call(s, "festival.exchangeItem", 0) == "err"
    assert await call(s, "festival.buyCard") == []


async def test_guild_tech(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(world.table("GUILDBOSS_SKILL")[20001], "openlevel", 1)
    s = await _character(world, 9304)
    uid = s.uid or 0
    assert await call(s, "guildskill.getBellyPurchaseTimes") == 5
    world.database.update(user.TABLE, {"belly_num": 0, "gold_num": 0}, [("uid", "=", uid)])
    with pytest.raises(RpcError):
        await call(s, "guildskill.PurchaseTechPoint", 0)  # no belly
    with pytest.raises(RpcError):
        await call(s, "guildskill.plusGuildTechLv", 20001)  # no points
    user.add_resource(world, uid, "belly_num", 500_000)
    bought = await call(s, "guildskill.PurchaseTechPoint", 0)
    assert bought["TechPoint"] == 400 and bought["times"] == 4
    up = await call(s, "guildskill.plusGuildTechLv", 20001)
    cost = int(world.table("ST_LV")[10101][1]["experience"])
    assert up["allLV"]["level"][20001] == 1 and up["TechPoint"] == 400 - cost
    with pytest.raises(RpcError):
        await call(s, "guildskill.plusGuildTechLv", 20002)  # not open


async def test_gift_code_mails_items(world: World) -> None:
    s = await _character(world, 9305)
    uid = s.uid or 0
    assert (await call(s, "reward.getGiftByCode", "hello"))["ret"] == "err"
    assert (await call(s, "reward.getGiftByCode", "1*1"))["ret"] == "err"  # no such item
    assert (await call(s, "reward.getGiftByCode", "120013*3"))["ret"] == "ok"
    mails = world.database.select("t_mail", ["va_extra"], [("reciever_uid", "=", uid), ("template_id", "=", 1101)])
    assert len(mails) == 1 and mails[0]["va_extra"]["data"][1] == {"item_template_id": 120013, "item_number": 3}
    assert (await call(s, "elvessystem.getUserElvesInfo")) == []


async def test_spring_festival_welfare(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 9306)
    uid = s.uid or 0
    with pytest.raises(RpcError):  # ended in 2024
        await call(s, "reward.getSprFestWelfareInfo")
    conf = world.table("REWARD_SPRFEST_WELFARE")
    patched = copy.deepcopy(conf)
    event_dates.patcher()["REWARD_SPRFEST_WELFARE"](patched)
    assert int(patched["end_time"]) == event_dates.END_TS
    monkeypatch.setitem(conf, "end_time", event_dates.END_TS)
    assert await call(s, "reward.getSprFestWelfareInfo") == {"day": 1, "recieve": 0, "ret": "ok"}
    assert (await call(s, "reward.recieveSprFestWelfare", 2))["ret"] == "err"  # day 2 not reached
    assert (await call(s, "reward.recieveSprFestWelfare", 1))["ret"] == "ok"
    assert (await call(s, "reward.recieveSprFestWelfare", 1))["ret"] == "err"  # taken
    assert (await call(s, "reward.getSprFestWelfareInfo"))["recieve"] == 2
    # a week of logins: the seventh gift starts the week again
    world.database.update("t_reward_sprfestwelfare", {"day": 7, "recieve": 0xFE & ~(1 << 7)}, [("uid", "=", uid)])
    last = await call(s, "reward.recieveSprFestWelfare", 7)
    assert last["ret"] == "ok" and last["day"] == 0 and last["recieve"] == 0
