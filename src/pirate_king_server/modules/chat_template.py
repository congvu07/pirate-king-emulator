"""System chat announcements (``rpcfw/module/chat/ChatTemplate.class.php``, ``ChatTemplateID``).

A message is ``{template_id, template_data}``; the client fills its own text for the id with the data (a player is
``{uid, utid, uname}``, an item its ``itemInfo``, other values tagged dicts such as ``{copy_id: n}``). They go out
from the system sender on the channel rpcfw used: the broadcast banner (100), the system channel (2), world (1), a
camp (4), a guild or one player.

Items gained: red quality (5) is told to the player's camp (or only to the player when it has none), purple and
above (6+) to the world; goodwill gifts never.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ..world import World
from . import chat, item, user

#: ``ItemDef::ITEM_QUALITY_*``
QUALITY_RED, QUALITY_PURPLE, QUALITY_GOLD = 5, 6, 7
#: ``ChatDef``
STACKABLE, NOT_STACKABLE = "item_stackable", "item_not_stackable"

#: ``ChatTemplateID`` (the ones sent by ported modules)
#: ``ChatTemplateID``: the arena round (lock, top three, open again)
MSG_ARENA_END, MSG_ARENA_AWARD, MSG_ARENA_LUCKY_AWARD, MSG_ARENA_START = 1, 2, 3, 4
#: the arena fights: first place taken, a streak ended, a streak (15/20/30/50), a climb (200/500/800/1000)
MSG_ARENA_TOP_CHANGE, MSG_ARENA_CONSECUTIVE_END, MSG_ARENA_CONSECUTIVE_0, MSG_ARENA_LEVELUP_0 = 5, 6, 7, 11
MSG_ARENA_TOP_FAILED = 15
MSG_TASK_END_101 = 101
MSG_ACHIEVEMENT_END = 201
MSG_TITLE_GET = 301
MSG_TREASURE_MAP = 401
MSG_TREASURE_ITEM = (402, 403)
MSG_TREASURE_EXCHANGE_ITEM = (404, 405)
MSG_COPY_END = 501
MSG_BOSS_BEING_START, MSG_BOSS_BEING_START_BC = 701, 702
MSG_BOSS_START, MSG_BOSS_START_BC = 703, 704
MSG_BOSS_KILL, MSG_BOSS_KILL_BC = 705, 706
MSG_BOSS_ATTACK_HP_FIRST, MSG_BOSS_ATTACK_HP_SECOND, MSG_BOSS_ATTACK_HP_THIRD = 707, 708, 709
MSG_BOSS_ATTACK_HP, MSG_BOSS_ATTACK_HP_ONLY_ONE, MSG_BOSS_ATTACK_HP_ONLY_TWO = 710, 711, 712
MSG_ITEM = (801, 802)
MSG_FRAGMENT_ITEM = (803, 804)
MSG_TALK_HERO = 901
MSG_SMELTING_ITEM = (1001, 1002)
MSG_SMELTING_EXCHANGE_ITEM = (1003, 1004)
MSG_DAYTASK_ITEM = (1101, 1102)
MSG_EXPLORE_ITEM = (1201, 1202)
MSG_CHALLENGE_SEMIFINAL, MSG_CHALLENGE_FINAL = 1401, 1402
MSG_CHALLENGE_SEMIFINAL_NULL, MSG_CHALLENGE_FINAL_NULL = 1403, 1404
MSG_CHALLENGE_LUCKY_PRIZE, MSG_CHALLENGE_SUPER_LUCKY_PRIZE = 1405, 1406
MSG_VIP_LEVEL_UP1, MSG_VIP_LEVEL_UP2 = 1501, 1502
MSG_UPGRADE_GOLD_ITEM = 1601
MSG_FESTIVAL_EX_ITEM = 1701
MSG_HONOUR_EX_ITEM = 1802
MSG_NPC_TREASURE_BEGIN_SYS, MSG_NPC_TREASURE_BEGIN_BRO = 2001, 2002
MSG_NPC_TREASURE_END_SYS, MSG_NPC_TREASURE_END_BRO = 2003, 2004
MSG_DIG_TREASURE = 2101
MSG_ABYSS_ITEM = 2201
MSG_CHARITY = {level: 10000 + level for level in range(1, 9)}


def message(template_id: int, data: list[Any]) -> dict[str, Any]:
    """``makeMessage``"""
    return {"template_id": template_id, "template_data": data}


def user_info(world: World, uid: int) -> dict[str, Any]:
    """``getTemplateUserInfo``"""
    fields = user.get_fields(world, uid, ["uname", "utid"])
    return {"uid": uid, "utid": int(fields["utid"]), "uname": fields["uname"]}


# -- channels ---------------------------------------------------------------------------------------------------------
def broadcast(world: World, msg: dict[str, Any]) -> None:
    """``ChatLogic::sendBroadCast``"""
    chat.send_all(world, chat.SYS_UID, chat.BROADCAST, msg)


def system(world: World, msg: dict[str, Any]) -> None:
    """``ChatLogic::sendSystem``"""
    chat.send_system(world, msg)


def world_channel(world: World, msg: dict[str, Any]) -> None:
    """``ChatLogic::sendWorld`` from the system"""
    chat.send_all(world, chat.SYS_UID, chat.WORLD, msg)


def group(world: World, group_id: int, msg: dict[str, Any]) -> None:
    """``ChatLogic::sendGroup`` from the system"""
    chat.send_filtered(world, chat.SYS_UID, chat.GROUP, "group", group_id, msg)


def personal(world: World, uids: Iterable[int], msg: dict[str, Any]) -> None:
    """``ChatLogic::sendSystemByPersonal``"""
    chat.send_system_to(world, list(uids), msg)


# -- items ------------------------------------------------------------------------------------------------------------
def prepare_items(world: World, item_ids: Iterable[int]) -> dict[str, Any]:
    """``prepareItem``: stackable items as template counts, the others by id."""
    out: dict[str, Any] = {STACKABLE: {}, NOT_STACKABLE: []}
    for item_id in item_ids:
        row = item.get(world, int(item_id))
        if row is None:
            continue
        template_id = int(row["item_template_id"])
        if item.stackable(world, template_id) > 1:
            out[STACKABLE][template_id] = out[STACKABLE].get(template_id, 0) + int(row["item_num"])
        else:
            out[NOT_STACKABLE].append(int(item_id))
    return out


def _quality(world: World, template_id: int) -> int:
    return int(item.attr(world, template_id, "item_quality") or 0)


def _gained(world: World, items: dict[str, Any], skip_goodwill: bool = True) -> list[tuple[int, dict[str, Any]]]:
    """(quality, item info) of each item announced."""
    out: list[tuple[int, dict[str, Any]]] = []
    for template_id, num in items[STACKABLE].items():
        if skip_goodwill and item.item_type(world, int(template_id)) == item.GOODWILL:
            continue
        out.append((_quality(world, int(template_id)),
                    {"item_id": item.NO_ITEM, "item_template_id": int(template_id), "item_num": int(num)}))
    for item_id in items[NOT_STACKABLE]:
        row = item.get(world, int(item_id))
        if row is not None:
            out.append((_quality(world, int(row["item_template_id"])), item.info(world, row)))
    return out


def item_quality(world: World, uid: int, group_id: int, items: dict[str, Any], template_ids: tuple[int, int],
                 send_red: bool = True) -> None:
    """``sendItemQuality``: red items to the camp (or the player), purple and better to the world."""
    red, purple = template_ids
    who = user_info(world, uid)
    for quality, info in _gained(world, items):
        if quality == QUALITY_RED and send_red:
            msg = message(red, [who, info])
            if group_id:
                group(world, group_id, msg)
            else:
                personal(world, [uid], msg)
        elif quality >= QUALITY_PURPLE:
            world_channel(world, message(purple, [who, info]))


def items_gained(world: World, uid: int, item_ids: Iterable[int], template_ids: tuple[int, int] = MSG_ITEM,
                 send_red: bool = True) -> None:
    """``prepareItem`` + ``sendCommonItem`` (or another pair) for the player's camp."""
    item_ids = list(item_ids)
    if not item_ids:
        return
    group_id = int(user.get_fields(world, uid, ["group_id"])["group_id"])
    item_quality(world, uid, group_id, prepare_items(world, item_ids), template_ids, send_red)


def ex_item(world: World, uid: int, item_id: int, template_id: int) -> None:
    """``sendExMsg`` (``sendHonourExItem``, ``sendFextivalExItem``): a red or better item bought, on the system
    channel."""
    row = item.get(world, int(item_id)) if item_id else None
    if row is None or _quality(world, int(row["item_template_id"])) < QUALITY_RED:
        return
    system(world, message(template_id, [user_info(world, uid), item.info(world, row)]))


def upgrade_item(world: World, uid: int, original: dict[str, Any], upgraded: dict[str, Any]) -> None:
    """``sendUpgradeItem``: a purple item made gold. ``original`` / ``upgraded`` are item rows."""
    if (_quality(world, int(original["item_template_id"])) == QUALITY_PURPLE
            and _quality(world, int(upgraded["item_template_id"])) == QUALITY_GOLD):
        system(world, message(MSG_UPGRADE_GOLD_ITEM, [user_info(world, uid), item.info(world, original),
                                                      item.info(world, upgraded)]))


def fragment_item(world: World, uid: int, fragment: dict[str, Any], item_ids: Iterable[int]) -> None:
    """``sendFragmentItem``: the item a set of fragments made (``fragment``: the fragments' item info)."""
    gained = _gained(world, prepare_items(world, item_ids), skip_goodwill=False)
    if not gained:
        return
    quality, info = gained[-1]
    who = user_info(world, uid)
    if quality == QUALITY_RED:
        group_id = int(user.get_fields(world, uid, ["group_id"])["group_id"])
        msg = message(MSG_FRAGMENT_ITEM[0], [who, fragment, info])
        if group_id:
            group(world, group_id, msg)
        else:
            personal(world, [uid], msg)
    elif quality >= QUALITY_PURPLE:
        world_channel(world, message(MSG_FRAGMENT_ITEM[1], [who, fragment, info]))


# -- events -----------------------------------------------------------------------------------------------------------
def tagged(world: World, uid: int, template_id: int, key: str, value: Any, channel: str = "broadcast") -> None:
    """The many ``[user, {key: value}]`` messages: copy end, task end, achievement, title, treasure map, talk."""
    msg = message(template_id, [user_info(world, uid), {key: value}])
    (world_channel if channel == "world" else broadcast)(world, msg)


def boss_being_start(world: World, boss_id: int) -> None:
    system(world, message(MSG_BOSS_BEING_START, [{"boss_id": boss_id}]))
    broadcast(world, message(MSG_BOSS_BEING_START_BC, [{"boss_id": boss_id}]))


def boss_start(world: World, boss_id: int) -> None:
    system(world, message(MSG_BOSS_START, [{"boss_id": boss_id}]))
    broadcast(world, message(MSG_BOSS_START_BC, [{"boss_id": boss_id}]))


def boss_kill(world: World, killer: int, boss_id: int, reward: Any) -> None:
    who = user_info(world, killer)
    system(world, message(MSG_BOSS_KILL, [who, {"boss_id": boss_id}, {"boss_reward": reward}]))
    broadcast(world, message(MSG_BOSS_KILL_BC, [who, {"boss_id": boss_id}]))


def boss_attack_place(world: World, uid: int, boss_id: int, order: int) -> None:
    """``sendBossAttackHPFirst`` / ``Second`` / ``Third``"""
    template_id = (MSG_BOSS_ATTACK_HP_FIRST, MSG_BOSS_ATTACK_HP_SECOND, MSG_BOSS_ATTACK_HP_THIRD)[order - 1]
    broadcast(world, message(template_id, [user_info(world, uid), {"boss_id": boss_id}]))


def boss_attack_hp(world: World, boss_id: int, top: list[tuple[int, str, Any]]) -> None:
    """``sendBossAttackHP``: the first three by damage, each (uid, damage percent, reward)."""
    if not top:
        return
    data: list[Any] = [{"boss_id": boss_id}]
    for uid, percent, _reward in top:
        data += [user_info(world, uid), percent]
    data += [{"boss_reward": reward} for _uid, _percent, reward in top]
    template_id = (MSG_BOSS_ATTACK_HP_ONLY_ONE, MSG_BOSS_ATTACK_HP_ONLY_TWO, MSG_BOSS_ATTACK_HP)[len(top) - 1]
    system(world, message(template_id, data))


def vip_level_up(world: World, uid: int, vip: int, banner: bool) -> None:
    """``sendSysVipLevelUp1`` (system channel) / ``sendBroadcastVipLevelUp2`` (the banner)."""
    msg = message(MSG_VIP_LEVEL_UP2 if banner else MSG_VIP_LEVEL_UP1, [user_info(world, uid), {"vip": vip}])
    (broadcast if banner else system)(world, msg)


def charity(world: World, uid: int, level: int) -> None:
    """``sendWorldCharity1``-``8``"""
    if level in MSG_CHARITY:
        world_channel(world, message(MSG_CHARITY[level], [user_info(world, uid), {"charity": ""}]))


def npc_treasure(world: World, begin: bool) -> None:
    """``sendNpcTreasuerBegin`` / ``End``"""
    sys_id, bro_id = ((MSG_NPC_TREASURE_BEGIN_SYS, MSG_NPC_TREASURE_BEGIN_BRO) if begin
                      else (MSG_NPC_TREASURE_END_SYS, MSG_NPC_TREASURE_END_BRO))
    system(world, message(sys_id, []))
    broadcast(world, message(bro_id, []))


def arena_top_failed(world: World, attacker: int, top: int, brid: int) -> None:
    """``sendArenaTopFailed``: the arena's first place taken."""
    system(world, message(MSG_ARENA_TOP_FAILED, [user_info(world, attacker), user_info(world, top), {"brid": brid}]))


def challenge_fight(world: World, final: bool, winner: int, loser: int | None, brid: int = 0) -> None:
    """``sendChanlledgeSemifinal`` / ``Final`` (and their ``Null`` forms, a place without a rival)."""
    who = user_info(world, winner)
    if loser:
        template_id = MSG_CHALLENGE_FINAL if final else MSG_CHALLENGE_SEMIFINAL
        system(world, message(template_id, [who, user_info(world, loser), {"brid": brid}]))
    else:
        template_id = MSG_CHALLENGE_FINAL_NULL if final else MSG_CHALLENGE_SEMIFINAL_NULL
        system(world, message(template_id, [who]))


def challenge_lucky(world: World, uids: list[int], super_lucky: bool) -> None:
    """``sendChanlledgeLuckyPrize`` (the lucky cheerers) / ``sendChanlledgeSuperLuckyPrize`` (the one)."""
    if super_lucky:
        system(world, message(MSG_CHALLENGE_SUPER_LUCKY_PRIZE, [user_info(world, uids[0])]))
    else:
        system(world, message(MSG_CHALLENGE_LUCKY_PRIZE, [{"users": [user_info(world, u) for u in uids[:5]]}]))
