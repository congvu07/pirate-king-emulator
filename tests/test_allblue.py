"""All Blue: gathering, sea monsters, the fish farm."""

from __future__ import annotations

import time
from typing import Any

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import allblue, battle, switch, user
from pirate_king_server.world import World


async def _ready(world: World, pid: int = 8301) -> tuple[Any, int]:
    s = await _character(world, pid, name="Nami")
    uid = s.uid or 0
    switch.open_switches(world, uid, [switch.ALLBLUE])
    user.add_resource(world, uid, "belly_num", 1_000_000)
    user.add_resource(world, uid, "gold_num", 1000)
    return s, uid


async def test_gathering_and_monster(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s, uid = await _ready(world)
    info = await call(s, "allblue.getAllBlueInfo")
    assert info["bellyTimes"] == {g: 5 for g in allblue.GROUNDS} and info["aliveTimes"] == 3
    assert info["monster_ary"] == []

    # every gathering brings up a monster here
    monkeypatch.setattr(allblue.random, "randint", lambda a, b: 0)
    belly = user.get_fields(world, uid, ["belly_num"])["belly_num"]
    got = await call(s, "allblue.collectAllBule", 1, False, 0)
    assert got["ret"] == "ok" and got["res"]["items"]
    assert user.get_fields(world, uid, ["belly_num"])["belly_num"] == belly - 50 * user.master_level(world, uid)
    (met,) = got["res"]["monster_ary"]
    assert met["times"] == 3
    assert (await call(s, "allblue.getAllBlueInfo"))["bellyTimes"][1] == 4
    for _ in range(4):
        await call(s, "allblue.collectAllBule", 1, True, 1)
    assert (await call(s, "allblue.collectAllBule", 1, False, 0))["ret"] == "noTimes"

    # a level-1 character loses to the monster: one fight fewer
    assert (await call(s, "allblue.atkSeaMonster", met["monsterid"] + 1))["ret"] == "err"
    fight = await call(s, "allblue.atkSeaMonster", met["monsterid"])
    assert fight["ret"] == "ok" and fight["appraisal"] > battle.APPRAISAL["D"]
    assert fight["reward"]["aliveTimes"] == 2 and fight["reward"]["monster_ary"][0]["times"] == 2


async def test_fish_farm(world: World) -> None:
    s, uid = await _ready(world, 8302)
    info = await call(s, "allblue.farmFishInfo")
    vip = world.table("VIP")[user.get_fields(world, uid, ["vip"])["vip"]]
    assert info["fftimes"] == 3 + vip["free_farmfish_times"] and info["fishqueue"][0]["qstatus"] == 1 and info["fishqueue"][1]["qstatus"] == 0
    gold = user.get_fields(world, uid, ["gold_num"])["gold_num"]
    assert await call(s, "allblue.openFishQueue", 1) == "ok"
    assert await call(s, "allblue.openFishQueue", 1) == "opended"
    gold -= 5  # the second pond
    assert user.get_fields(world, uid, ["gold_num"])["gold_num"] == gold

    assert (await call(s, "allblue.farmFish", 0))["ret"] == "noKrill"
    fry = (await call(s, "allblue.catchKrills", 0))["fish"]
    assert len(fry) == 5 and len(set(fry)) == 5
    caught = await call(s, "allblue.catchKrill", 0)
    assert caught["fish"] in fry and len(caught["fishinfo"]) == 4
    assert user.get_fields(world, uid, ["gold_num"])["gold_num"] == gold  # the first catch is free
    farmed = await call(s, "allblue.farmFish", 0)
    assert farmed["ret"] == "ok" and farmed["fishqueue"][0]["fishid"] == caught["fish"]
    assert farmed["fishqueue"][0]["fishnum"] == 20
    assert (await call(s, "allblue.fishing", 0))["ret"] == "noRipe"
    assert await call(s, "allblue.farmFish", 0) == "noPermission"

    # ripe: harvest 20 fish, the pond is empty again
    row = allblue.load(world, uid)
    row["va_farmfish_queueInfo"][0]["etime"] = int(time.time()) - 1
    allblue.save(world, row)
    harvest = await call(s, "allblue.fishing", 0)
    assert harvest["ret"] == "ok" and harvest["item"] == {"item_template_id": caught["fish"], "item_num": 20}
    assert (await call(s, "allblue.farmFishInfo"))["fftimes"] == 2 + vip["free_farmfish_times"]


async def test_friend_ponds(world: World) -> None:
    s, uid = await _ready(world, 8303)
    other = await _character(world, 8304, name="Usopp")
    await call(s, "friend.addFriend", other.uid)
    page = await call(s, "allblue.getFriendList", 1, 10)
    assert page["userinfo"][other.uid]["isthief"] == 0 and "htid" in page["userinfo"][other.uid]
    pond = await call(s, "allblue.goFriendFishpond", other.uid)
    assert pond["ret"] == "ok" and pond["myself"]["tftimes"] == 5
    assert (await call(s, "allblue.thiefFish", other.uid, 0))["ret"] == "noFish"
    assert (await call(s, "allblue.wishFish", other.uid, 0))["ret"] == "noFish"
