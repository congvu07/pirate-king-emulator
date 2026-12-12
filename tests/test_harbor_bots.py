"""Harbour bots (``modules/harbor_bots.py``)."""

from __future__ import annotations

from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import (
    formation,
    harbor_bots,
    hero,
    kitchen,
    port,
    sailboat,
    switch,
    user,
    user_attack,
    vassal,
)
from pirate_king_server.rpc import Session
from pirate_king_server.world import World


def _set_level(world: World, uid: int, level: int) -> None:
    world.database.update(hero.HERO_TABLE, {"level": level}, [("hid", "=", hero.master_row(world, uid)["hid"])])


async def _captain(world: World, pid: int, port_id: int, level: int = 30) -> Session:
    s = await _character(world, pid, name=f"Cap{pid}")
    uid = s.uid or 0
    _set_level(world, uid, level)
    switch.open_switches(world, uid, [user_attack.SWITCH_PORT_ATTACK, vassal.SWITCH_VASSAL])
    port.move_into_port(world, uid, port_id)
    return s


async def test_bots_moor_in_the_harbour(world: World) -> None:
    s = await _captain(world, 9701, 7)  # town 2 has one harbour, neutral
    info = await call(s, "port.selfBerthInfo")
    bots = harbor_bots._bots_in(world, 7)
    assert len(bots) == harbor_bots.BOTS_PER_PORT
    assert {b["uid"] for b in info["data"].values()} == {s.uid, *bots}
    camps = [int(user.get_fields(world, b, ["group_id"])["group_id"]) for b in bots]
    assert sorted(set(camps)) == [1, 2, 3]  # a neutral harbour mixes the camps
    levels = sorted(user.master_level(world, b) for b in bots)
    assert levels == sorted(30 + o for o in harbor_bots.LEVEL_OFFSETS)
    for bot in bots:
        assert harbor_bots.is_bot(world, bot)
        assert switch.is_open(world, bot, user_attack.SWITCH_PORT_ATTACK)
        crew = hero.recruited(world, bot)
        assert len(crew) == 1 + harbor_bots._crew_size(user.master_level(world, bot))
        assert all(int(r["curHp"]) == hero.max_hp(world, r) for r in crew.values())
        fmt = formation.all_formations(world, bot)[formation.INIT_FORMATION_ID]
        assert {int(fmt[k]) for k in formation.KEYS if int(fmt[k])} == set(crew)
    # Looking again adds none.
    await call(s, "port.portBerthInfo", 7, 1)
    assert harbor_bots._bots_in(world, 7) == bots


async def test_camp_harbours_hold_their_camp(world: World) -> None:
    s = await _captain(world, 9702, 8)
    await call(s, "port.selfBerthInfo")
    for port_id in harbor_bots._ports_of_town(world, 3):
        bots = harbor_bots._bots_in(world, port_id)
        assert len(bots) == harbor_bots.BOTS_PER_PORT
        port_type = int(world.table("PORT")[port_id]["port_type"])
        if port_type in harbor_bots.CAMPS:
            assert {int(user.get_fields(world, b, ["group_id"])["group_id"]) for b in bots} == {port_type}


async def test_attack_and_conquer_a_bot(world: World) -> None:
    s = await _captain(world, 9703, 7)
    uid = s.uid or 0
    await call(s, "port.selfBerthInfo")
    bots = harbor_bots._bots_in(world, 7)
    target = bots[0]
    ret = await call(s, "user.attack", target)
    assert ret["error_code"] == 10000 and ret["fight_ret"]  # quests 124 / 1029 count any harbour attack
    world.database.update(user.TABLE, {"fight_cdtime": 0}, [("uid", "=", uid)])
    ret = await call(s, "vassal.conquer", bots[1])
    assert ret["ret"] == "ok" and ret["atk"]["fightRet"]  # quest 14102
    # Bots mend at the dock.
    await call(s, "port.selfBerthInfo")
    assert all(int(r["curHp"]) == hero.max_hp(world, r) for r in hero.recruited(world, target).values())


async def test_bots_keep_up_and_stay_out_of_camp_counts(world: World) -> None:
    s = await _captain(world, 9704, 7, level=20)
    uid = s.uid or 0
    await call(s, "port.selfBerthInfo")
    _set_level(world, uid, 40)
    await call(s, "port.selfBerthInfo")
    assert min(user.master_level(world, b) for b in harbor_bots._bots_in(world, 7)) >= 40 - harbor_bots.RELEVEL_GAP
    # setGroup's least-populated camp ignores the bots (which are spread over all three camps here).
    assert (await call(s, "user.setGroup", 0))["group_id"] in (1, 2, 3)


async def test_order_dishes_from_a_bot(world: World) -> None:
    s = await _captain(world, 9705, 7)
    uid = s.uid or 0
    switch.open_switches(world, uid, [kitchen.SWITCH_KITCHEN, kitchen.SWITCH_ORDER_LIST])
    await call(s, "port.selfBerthInfo")
    bot = harbor_bots._bots_in(world, 7)[0]
    camp = int(user.get_fields(world, bot, ["group_id"])["group_id"])
    world.database.update(user.TABLE, {"group_id": camp}, [("uid", "=", uid)])  # orders stay within a camp
    level = user.master_level(world, bot)
    # The ship window shows the order button only when the card says the bot takes orders.
    assert (await call(s, "vassal.getInfoByUid", bot))["user"]["order_list"] == 1
    info = await call(s, "kitchen.getUserOrderInfo", bot)
    assert info["lv"] == level and info["kitchen_Lv"] == level
    dish = max(d for d, row in world.table("DISH").items() if int(row["need_lv"]) <= level)
    ret = await call(s, "kitchen.placeOrder", bot, dish)
    assert ret["targetUserBeOrderTimes"] == 1 and ret["userBelly"] > 0
    # A bot raised to the player's level gets a better kitchen at the next look.
    _set_level(world, uid, 60)
    await call(s, "port.selfBerthInfo")
    assert sailboat.cabin_level(world, bot, sailboat.KITCHEN) == user.master_level(world, bot) > level
