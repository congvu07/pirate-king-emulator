"""Vassals (``rpcfw/module/vassal``; ``t_vassal``, ``CAPTAIN_ROOM``, ``TRAIN_VASSAL``).

A character conquers another of its port (one execution, from the vassal execution first; a 3 s fight wait): a
battle against the target, or against the target's master when it already has one (``pillage``: the vassal changes
hands). A vassal fights its own master to revolt. The number of vassals grows with the level
(``subordinate_num_lvs``). Each vassal can be trained ``teach_times_max`` times a day: the master gets the course's
belly × the vassal's level, the vassal the same × the master's level. Battle notices are mails 1-16, training
notices 1001-1018; ``re.vassal.getChangeVassal`` tells the other side.

🧪 rpcfw locked the pair with memcache (``VassalLock``); here the database transaction does. Heroes keep their hp only
between factions (as rpcfw).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import game_date
from ..world import World
from . import achievements, battle, city, mail, user

TABLE = "t_vassal"
FIELDS = ["master_id", "vassal_id", "train_date", "train_num", "status"]
#: ``VassalDef::STATUS_*``
STATUS_DEL, STATUS_OK, STATUS_RELIEVE = 0, 1, 2
#: ``VassalConf``
CONQUER_CONSUME_EXECUTION, CONQUER_CDTIME, BATTLE_BJID = 1, 3, 27
#: ``BattleType::VASSAL`` / ``REVOLT``
BATTLE_VASSAL, BATTLE_REVOLT = 2, 10
#: ``SwitchDef::PORT_RESOURCE_AND_VASSAL`` / ``ORDER_LIST``
SWITCH_VASSAL, SWITCH_ORDER_LIST = 23, 31
#: ``TaskOperateType::CONQUER``
OPERATE_CONQUER = 42
PUSH_CHANGE = "re.vassal.getChangeVassal"
#: ``MailTemplateID``
MAIL_CONQUER = {True: 1, False: 2}
MAIL_PILLAGE = {True: 3, False: 4}
MAIL_BEING_CONQUER = {False: 6, True: 7}  # by "defended"
MAIL_BEING_PILLAGE = {False: 8, True: 9}
MAIL_REVOLT_MASTER = {True: 12, False: 13}
MAIL_SUBORDINATE_REVOLT = {False: 14, True: 15}
MAIL_GIVEN_UP = 16
MAIL_MOVE_PORT, MAIL_MASTER_MOVE_PORT, MAIL_SUBORDINATE_MOVE_PORT = 5, 10, 11
#: course -> (master's mail, vassal's mail); rpcfw sent course 8's vassal the riding mail
MAIL_TRAIN = {1: (1010, 1001), 2: (1011, 1002), 3: (1012, 1003), 4: (1013, 1004), 5: (1014, 1005),
              6: (1015, 1006), 7: (1016, 1007), 8: (1017, 1007), 9: (1018, 1009)}


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _check_open(session: Session) -> None:
    """``Vassal::checkEnter``"""
    from . import switch

    if not switch.is_open(session.world, _uid(session), SWITCH_VASSAL):
        raise RpcError("fake", "vassals not open")


def _today() -> int:
    """``Util::todayDate``: ``YYYYmmdd`` of the game day."""
    return int(game_date(time.time()).replace("-", ""))


def _rows(world: World, where: list[tuple[str, str, Any]]) -> list[dict[str, int]]:
    rows = world.database.select(TABLE, FIELDS, [*where, ("status", "=", STATUS_OK)])
    return [{k: int(v) for k, v in r.items()} for r in rows]


def vassals_of(world: World, master: int) -> dict[int, dict[str, int]]:
    """``getVslByMstId``"""
    return {r["vassal_id"]: r for r in _rows(world, [("master_id", "=", master)])}


def master_row(world: World, uid: int) -> dict[str, int] | None:
    """``getVslByVslId``: the row making ``uid`` someone's vassal."""
    rows = _rows(world, [("vassal_id", "=", uid)])
    return rows[0] if rows else None


def _pair(world: World, master: int, vassal: int, only_ok: bool = True) -> dict[str, int] | None:
    """``getVsl`` (``only_ok``) / ``getVslData``"""
    where: list[tuple[str, str, Any]] = [("master_id", "=", master), ("vassal_id", "=", vassal)]
    if only_ok:
        where.append(("status", "=", STATUS_OK))
    row = world.database.select_one(TABLE, FIELDS, where)
    return {k: int(v) for k, v in row.items()} if row else None


def _set(world: World, master: int, vassal: int, **values: int) -> None:
    """``updateOrInsert``"""
    if _pair(world, master, vassal, only_ok=False) is None:
        world.database.insert(TABLE, {"master_id": master, "vassal_id": vassal, "train_date": 0, "train_num": 0,
                                      "status": STATUS_OK, **values})
    else:
        world.database.update(TABLE, values, [("master_id", "=", master), ("vassal_id", "=", vassal)])


def _trains_today(row: dict[str, int]) -> int:
    return row["train_num"] if row["train_date"] == _today() else 0


def _person(world: World, uid: int) -> dict[str, Any]:
    """What the vassal lists show of a character."""
    from . import arena, guild, port

    fields = user.get_fields(world, uid, ["uname", "vip", "guild_id", "utid"])
    guild_id = int(fields["guild_id"])
    guild_name = ""
    if guild_id:
        row = guild.get_guild(world, guild_id)
        guild_name = row["name"] if row else ""
    bounty = achievements.bounty(world, uid)
    arena_row = world.database.select_one(arena.TABLE, ["position"], [("uid", "=", uid)])
    return {"uid": uid, "uname": fields["uname"], "vip": int(fields["vip"]), "guild_id": guild_id,
            "guild_name": guild_name, "utid": int(fields["utid"]),
            "master_htid": user.USER_INFO[int(fields["utid"])][1], "port_id": port.port_of(world, uid),
            "offer_reward": bounty["point"], "offer_reward_level": bounty["lv"],
            "arena_position": int(arena_row["position"]) if arena_row else 0}


def master_info(world: World, uid: int) -> dict[str, Any]:
    """``getMstInfo``: ``uid``'s master, with ``uid``'s training count of today ({} without a master)."""
    row = master_row(world, uid)
    if row is None:
        return {}
    return {**_person(world, row["master_id"]), "train_num": _trains_today(row), "train_date": _today()}


def _vassal_info(world: World, row: dict[str, int]) -> dict[str, Any]:
    return {**_person(world, row["vassal_id"]), "train_num": _trains_today(row), "train_date": _today()}


def _push(session: Session | World, uid: int, payload: dict[str, Any]) -> None:
    """``VassalMsg``: ``re.vassal.getChangeVassal`` to ``uid`` if online (never the requester)."""
    world = session if isinstance(session, World) else session.world
    target = world.session_of(uid)
    if target is None:
        return
    if isinstance(session, World):
        asyncio.ensure_future(target.push(PUSH_CHANGE, payload))
    else:
        city._send(session, target, PUSH_CHANGE, payload)


def reset_all(world: World, uid: int) -> None:
    """``EnVassal::resetAll`` (moving to another port): the character's vassals go free (``relieveByMstMovePort``)
    and it leaves its master (``breakoutMovePort``), with the notice mails."""
    me = mail.template_user(world, uid)
    freed = []
    for vassal_id in vassals_of(world, uid):
        world.database.update(TABLE, {"status": STATUS_RELIEVE},
                              [("master_id", "=", uid), ("vassal_id", "=", vassal_id), ("status", "=", STATUS_OK)])
        mail.send_system(world, vassal_id, MAIL_MASTER_MOVE_PORT, [me])
        _push(world, vassal_id, {"add": [], "del": {"master": [uid]}})
        freed.append(mail.template_user(world, vassal_id))
    master: dict[str, Any] = {}
    row = master_row(world, uid)
    if row is not None:
        world.database.update(TABLE, {"status": STATUS_RELIEVE},
                              [("master_id", "=", row["master_id"]), ("vassal_id", "=", uid)])
        mail.send_system(world, row["master_id"], MAIL_SUBORDINATE_MOVE_PORT, [me])
        _push(world, row["master_id"], {"add": [], "del": {"vassal": [uid]}})
        master = mail.template_user(world, row["master_id"])
    if freed or master:
        data: list[Any] = [master, *freed]
        data += [[] for _ in range(6 - len(data))]
        mail.send_system(world, uid, MAIL_MOVE_PORT, data)


def _battle_mail(world: World, receiver: int, template_id: int, data: list[Any], brid: int) -> None:
    mail._send(world, mail.BATTLE_MAIL, mail.SYSTEM_UID, receiver, template_id, "", "", {"data": data, "replay": brid})


# -- RPC methods -------------------------------------------------------------------------------------------------------
@rpc("vassal.getVassalAll")
def get_vassal_all(session: Session) -> dict[str, Any]:
    """``VassalLogic::getVslAll``: the day's training limit, the vassals and the master."""
    _check_open(session)
    world, uid = session.world, _uid(session)
    return {"train_num_per_vassal": int(world.table("CAPTAIN_ROOM")["teach_times_max"]),
            "vassal": [_vassal_info(world, r) for r in vassals_of(world, uid).values()],
            "master": master_info(world, uid)}


@rpc("vassal.getInfoByUid")
def get_info_by_uid(session: Session, uid: Any) -> dict[str, Any]:
    """``VassalLogic::getInfoByUid``: a character's card with its master and vassals."""
    from . import guild, switch

    world, uid = session.world, int(uid)
    if uid == 0:
        raise RpcError("fake", "uid 0")
    fields = user.get_fields(world, uid, ["uname", "atk_value", "protect_cdtime", "msg", "group_id", "guild_id"])
    guild_id = int(fields["guild_id"])
    row = guild.get_guild(world, guild_id) if guild_id else None
    card = {"uid": uid, "uname": fields["uname"], "level": user.master_level(world, uid),
            "akt_value": int(fields["atk_value"]), "protect_cdtime": int(fields["protect_cdtime"]),
            "msg": fields["msg"], "group_id": int(fields["group_id"]), "guild_id": guild_id,
            "guild_name": row["name"] if row else "",
            "order_list": 1 if switch.is_open(world, uid, SWITCH_ORDER_LIST) else 0}
    ret: dict[str, Any] = {"user": card, "master": {}, "vassal": []}
    mst = master_row(world, uid)
    if mst is not None:
        ret["master"] = {"uid": mst["master_id"],
                         "uname": user.get_fields(world, mst["master_id"], ["uname"])["uname"]}
    ret["vassal"] = [{"uid": v, "uname": user.get_fields(world, v, ["uname"])["uname"]} for v in vassals_of(world, uid)]
    return ret


@rpc("vassal.train")
def train(session: Session, course_id: Any, vassal_id: Any) -> dict[str, Any]:
    """``VassalLogic::train``"""
    from . import active

    world, uid, course_id, vassal_id = session.world, _uid(session), int(course_id), int(vassal_id)
    if vassal_id == 0:
        raise RpcError("fake", "vassal 0")
    _check_open(session)
    ret: dict[str, Any] = {"ret": "ok", "master_belly": 0, "vassal_belly": 0}
    row = _pair(world, uid, vassal_id)
    if row is None:
        ret["ret"] = "invalid"
        return ret
    done = _trains_today(row)
    if done >= int(world.table("CAPTAIN_ROOM")["teach_times_max"]):
        raise RpcError("fake", "no training left today for this vassal")
    course = world.table("TRAIN_VASSAL").get(course_id)
    if course is None or course_id not in MAIL_TRAIN:
        raise RpcError("fake", f"bad course {course_id}")
    master_level = user.master_level(world, uid)
    if master_level < int(course["need_level"]):
        raise RpcError("fake", f"course {course_id} needs level {course['need_level']}")
    _set(world, uid, vassal_id, train_date=_today(), train_num=done + 1)
    base = int(course["reward_belly"])
    master_belly = base * user.master_level(world, vassal_id)
    vassal_belly = base * master_level
    user.add_resource(world, uid, "belly_num", master_belly)
    user.add_resource(world, vassal_id, "belly_num", vassal_belly)  # vassal.getTrainBelly
    target = world.session_of(vassal_id)
    if target is not None:
        city._send(session, target, "re.user.updateUser",
                   {"belly_num": int(user.get_fields(world, vassal_id, ["belly_num"])["belly_num"])})
    to_master, to_vassal = MAIL_TRAIN[course_id]
    mail.send_system(world, uid, to_master, [mail.template_user(world, vassal_id), master_belly])
    mail.send_system(world, vassal_id, to_vassal, [mail.template_user(world, uid), vassal_belly])
    active.add_times(world, uid, active.SLAVE)  # EnActive::addPlaySlaveTimes
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_SLAVE)
    ret.update(master_belly=master_belly, vassal_belly=vassal_belly)
    return ret


@rpc("vassal.relieve")
def relieve(session: Session, vassal_id: Any) -> str:
    """``VassalLogic::relieve``: let a vassal go."""
    world, uid, vassal_id = session.world, _uid(session), int(vassal_id)
    if vassal_id == 0:
        raise RpcError("fake", "vassal 0")
    _check_open(session)
    if _pair(world, uid, vassal_id, only_ok=False) is None:
        return "ok"
    world.database.update(TABLE, {"status": STATUS_RELIEVE},
                          [("master_id", "=", uid), ("vassal_id", "=", vassal_id), ("status", "=", STATUS_OK)])
    mail.send_system(world, vassal_id, MAIL_GIVEN_UP, [mail.template_user(world, uid)])
    _push(session, vassal_id, {"add": [], "del": {"master": [uid]}})
    return "ok"


def _max_vassals(world: World, level: int) -> int:
    """``getMaxVslNum``"""
    num = 0
    tiers = world.table("CAPTAIN_ROOM")["subordinate_num_lvs"]
    for key in sorted(tiers):
        num = int(tiers[key]["max"])
        if level <= int(tiers[key]["lv"]):
            break
    return num


def _battle_type(world: World, uid: int, other: int) -> tuple[int, int, str]:
    """``battleType``: (kind, who is fought, refusal)."""
    mine = _pair(world, other, uid, only_ok=False)
    if mine is not None and mine["status"] == STATUS_OK:
        return BATTLE_REVOLT, other, "ok"
    vassals = vassals_of(world, uid)
    if len(vassals) >= _max_vassals(world, user.master_level(world, uid)):
        return BATTLE_VASSAL, other, "max_vassal"
    if other in vassals:
        return BATTLE_VASSAL, other, "is_vassal"
    their_master = master_row(world, other)
    return BATTLE_VASSAL, their_master["master_id"] if their_master else other, "ok"


@rpc("vassal.conquer")
def conquer(session: Session, other_uid: Any) -> dict[str, Any]:
    """``VassalLogic::conquer``"""
    from . import copy, port, task
    from .port import _fighters, _side

    world, uid, other = session.world, _uid(session), int(other_uid)
    _check_open(session)
    if other == 0:
        raise RpcError("fake", "uid 0")
    ret: dict[str, Any] = {"ret": "ok", "atk": [], "del_mst": 0, "add_vassal": [], "costExecution": 0}
    if port.port_of(world, uid) != port.port_of(world, other):
        ret["ret"] = "port_err"
        return ret
    kind, attacked, ret["ret"] = _battle_type(world, uid, other)
    if ret["ret"] != "ok":
        return ret
    fields = user.get_fields(world, uid, ["vassal_execution", "fight_cdtime", "group_id"])
    if int(fields["vassal_execution"]) + user.current_execution(world, uid) < CONQUER_CONSUME_EXECUTION:
        raise RpcError("fake", "not enough execution")
    if int(fields["fight_cdtime"]) > time.time():
        raise RpcError("fake", "fight wait not over")
    with world.database.transaction():
        fighters, ok = _fighters(world, uid)
        if not ok:
            ret["ret"] = "hp_err"
            return ret
        defenders, _ok = _fighters(world, attacked)
        result = battle.do_hero(world, _side(world, uid, fighters), _side(world, attacked, defenders), 0,
                                extra={"bgid": BATTLE_BJID, "musicId": 0, "type": kind})
        server = result["server"]
        user.add_fight_cd_time(world, uid, CONQUER_CDTIME)
        cur_hp: Any = []
        if int(fields["group_id"]) != int(user.get_fields(world, attacked, ["group_id"])["group_id"]):
            cur_hp = copy._sub_hero_hp(world, server["team1"])
            copy._sub_hero_hp(world, server["team2"])
        brid = int(server["brid"])
        won = battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]
        me, them = mail.template_user(world, uid), mail.template_user(world, attacked)
        cost = 0
        if kind == BATTLE_REVOLT:
            _battle_mail(world, uid, MAIL_REVOLT_MASTER[won], [them], brid)
            _battle_mail(world, attacked, MAIL_SUBORDINATE_REVOLT[not won], [me], brid)
            if won:
                cost = 1
                ret["del_mst"] = other
                world.database.update(TABLE, {"status": STATUS_RELIEVE},
                                      [("master_id", "=", other), ("vassal_id", "=", uid)])
                _push(session, other, {"add": [], "del": {"vassal": [uid]}})
        else:
            target = mail.template_user(world, other)
            _battle_mail(world, other, MAIL_BEING_CONQUER[not won], [me], brid)
            cost = 1
            if attacked != other:  # pillage: the target's master defends it
                data = [me, target] if not won else [target, me]
                _battle_mail(world, attacked, MAIL_BEING_PILLAGE[not won], data, brid)
                _battle_mail(world, uid, MAIL_PILLAGE[won], [them, target], brid)
                if won:
                    world.database.update(TABLE, {"status": STATUS_RELIEVE},
                                          [("master_id", "=", attacked), ("vassal_id", "=", other)])
                    _set(world, uid, other, status=STATUS_OK)
                    ret["add_vassal"] = _vassal_info(world, _pair(world, uid, other) or {})
                    _push(session, attacked, {"add": [], "del": {"vassal": [other]}})
                    _push(session, other, {"add": {"master": master_info(world, other)}, "del": []})
            else:
                _battle_mail(world, uid, MAIL_CONQUER[won], [them], brid)
                if won:
                    _set(world, uid, other, status=STATUS_OK)
                    ret["add_vassal"] = _vassal_info(world, _pair(world, uid, other) or {})
                    _push(session, other, {"add": {"master": master_info(world, other)}, "del": []})
        if cost:
            extra = int(user.get_fields(world, uid, ["vassal_execution"])["vassal_execution"])
            if cost > extra:
                user.sub_extra_execution(world, uid, "vassal_execution", extra)
                user.add_execution(world, uid, -(cost - extra))
            else:
                user.sub_extra_execution(world, uid, "vassal_execution", cost)
        ret["costExecution"] = cost
    task.notify_operate(world, uid, OPERATE_CONQUER)
    ret["atk"] = {"fightRet": result["client"],
                  "bloodPackage": int(user.get_fields(world, uid, ["blood_package"])["blood_package"]),
                  "curHp": cur_hp, "appraisal": server["appraisal"]}
    return ret
