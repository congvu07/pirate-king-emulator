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
    harvest_size = int(allblue._fish(world)[caught["fish"]]["get_fish_count"])  # 10 or 20, by the fish
    assert farmed["fishqueue"][0]["fishnum"] == harvest_size
    assert (await call(s, "allblue.fishing", 0))["ret"] == "noRipe"
    assert await call(s, "allblue.farmFish", 0) == "noPermission"

    # ripe: harvest the fish, the pond is empty again
    row = allblue.load(world, uid)
    row["va_farmfish_queueInfo"][0]["etime"] = int(time.time()) - 1
    allblue.save(world, row)
    harvest = await call(s, "allblue.fishing", 0)
    assert harvest["ret"] == "ok" and harvest["item"] == {"item_template_id": caught["fish"], "item_num": harvest_size}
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


async def test_ponds_go_out_as_an_array(world: World) -> None:
    """The client reads ``fishqueue`` as an Array (``MyFishProxy.setOrderListData`` loops over its length); sent as
    an object it showed no pond and nothing could be bred."""
    from pirate_king_server.protocol import amf3

    s, _ = await _ready(world, 8303)
    for reply in (await call(s, "allblue.farmFishInfo"), await call(s, "allblue.getFarmFishInfo")):
        assert isinstance(reply["fishqueue"], amf3.PhpArray)
        encoded = amf3.encode(reply, php=True)
        assert amf3.decode(encoded)["fishqueue"] == [dict(q) for _, q in sorted(reply["fishqueue"].items())]


def _bot_with_ponds(world: World) -> tuple[int, int]:
    """A harbour bot whose pond 0 is ripe and pond 1 growing; returns (bot, the fish in pond 0)."""
    from pirate_king_server.modules import harbor_bots

    bot = harbor_bots._create(world, 0, 1, 30)
    allblue.stock_bot_ponds(world, bot)
    row = allblue.load(world, bot)
    queues = row["va_farmfish_queueInfo"]
    now = int(time.time())
    for queue_id, (begin, end) in {0: (now - 9000, now - 10), 1: (now - 100, now + 9000)}.items():
        queues[queue_id].update(fishid=200001, btime=begin, etime=end, fstatus=allblue.FISH_FARM, tfcount=0,
                                wfcount=0, thief=[], wisher=[])
    allblue.save(world, row)
    return bot, 200001


async def test_steal_and_bless_at_a_bot(world: World) -> None:
    """Stealing takes a tenth of the harvest from a friend's ripe pond; blessing makes a growing fish ripen 30 minutes
    sooner and pays the blesser; both come back as pushes; a pond can't be robbed twice by the same thief."""
    from test_gameplay import _pushes

    s, uid = await _ready(world, 8305)
    bot, fish = _bot_with_ponds(world)
    await call(s, "friend.addFriend", bot)
    page = await call(s, "allblue.getFriendList", 1, 10)
    assert page["userinfo"][bot]["isthief"] == 1 and page["userinfo"][bot]["iswish"] == 1
    assert (await call(s, "allblue.thiefFish", bot, 1))["ret"] == "noRipe"

    sent = _pushes(s)
    assert await call(s, "allblue.thiefFish", bot, 0) == {"ret": "ok"}
    names = [name for name, _ in sent]
    assert "fish.steal" in names and "re.bag.bagInfo" in names
    added = next(p for n, p in sent if n == "fish.add")
    take = -(-int(allblue._fish(world)[fish]["get_fish_count"]) // 10)
    assert added["ret"] == "ok" and added["res"]["item_template_id"] == fish and added["res"]["item_num"] == take
    assert added["res"]["queueInfo"][0]["thief"] == 1
    assert (await call(s, "allblue.thiefFish", bot, 0))["ret"] == "qStolen"
    assert allblue.load(world, bot)["va_farmfish_queueInfo"][0]["tfcount"] == 1
    assert (await call(s, "allblue.goFriendFishpond", bot))["myself"]["tftimes"] == 4

    etime = allblue.load(world, bot)["va_farmfish_queueInfo"][1]["etime"]
    belly = user.get_fields(world, uid, ["belly_num"])["belly_num"]
    sent.clear()
    assert await call(s, "allblue.wishFish", bot, 1) == {"ret": "ok"}
    assert next(p for n, p in sent if n == "fish.willFriend")["ret"] == "ok"
    assert allblue.load(world, bot)["va_farmfish_queueInfo"][1]["etime"] == etime - 1800
    level = user.master_level(world, uid)
    assert user.get_fields(world, uid, ["belly_num"])["belly_num"] == belly + 200 * level
    assert (await call(s, "allblue.wishFish", bot, 1))["ret"] == "qWished"
    assert (await call(s, "allblue.wishFish", bot, 0))["ret"] == "ripe"


async def test_steal_from_a_vassal(world: World) -> None:
    """A vassal's fish can be stolen while growing, and then the vassal is paid for it; the vassal lists show it."""
    from pirate_king_server.modules import vassal

    s, uid = await _ready(world, 8306)
    bot, fish = _bot_with_ponds(world)
    assert (await call(s, "allblue.thiefFish", bot, 1))["ret"] == "err"  # neither a friend nor a vassal
    vassal._set(world, uid, bot)
    listed = await call(s, "allblue.getSubordinateList")
    assert listed[bot]["isthief"] == 1 and listed[bot]["uid"] == bot
    growing = await call(s, "allblue.getSubordinateFishList")
    assert growing[0]["uid"] == bot and fish in {f["fishid"] for f in growing[0]["fishinfo"]}
    assert (await call(s, "allblue.goFriendFishpond", bot))["issubord"] is True
    belly = user.get_fields(world, bot, ["belly_num"])["belly_num"]
    assert await call(s, "allblue.thiefFish", bot, 1) == {"ret": "ok"}
    paid = int(allblue._fish(world)[fish]["rand_steal_compention"]) * user.master_level(world, bot)
    assert user.get_fields(world, bot, ["belly_num"])["belly_num"] == belly + paid


def test_bots_restock_their_ponds(world: World) -> None:
    """🧪 A bot's empty pond, or a ripe one robbed as often as allowed, gets a new fish; the rest are kept."""
    bot, _ = _bot_with_ponds(world)
    row = allblue.load(world, bot)
    queues = row["va_farmfish_queueInfo"]
    queues[0]["tfcount"] = 2
    queues[2].update(fishid=0)
    kept = dict(queues[1])
    allblue.save(world, row)
    allblue.stock_bot_ponds(world, bot)
    after = allblue.load(world, bot)["va_farmfish_queueInfo"]
    assert after[0]["tfcount"] == 0 and after[0]["fishid"] and after[2]["fishid"]
    assert after[1]["fishid"] == kept["fishid"] and after[1]["etime"] == kept["etime"]
    assert all(q["qstatus"] == allblue.QUEUE_OPEN and q["isboot"] == 0 for q in after.values())
