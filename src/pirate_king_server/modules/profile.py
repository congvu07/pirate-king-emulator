"""Small ``user.*`` calls (``rpcfw/module/user/User.class.php``): purchases, settings, rankings, other players.

* Purchases: health packs (``buyBloodPackage``: 1 belly per 50 HP, or per a third of the medical room's level when
  that is more), stamina (``buyExecution``: ``VIP.execution_gold`` a day), extra hero places (``openHeroPos``:
  50 gold × place number), gem experience (``buyGemExp``, ``GEM_EXP_GOLD``).
* Settings: choosing a camp (``setGroup``; 0 picks the least-populated camp and gives 100 gold), the motto
  (``updateMsg``, 30 characters), showing the outfit (``showDress``).
* Rankings (``getTop`` / ``getSelfOrder``): level, prestige, arena; achievements and campaigns are not ported
  (empty). Looking at other players: ``getSimpleInfo``, ``unameToUid``, ``getOtherUserRctHeroes``,
  ``getTopUserInfo``.

🧪 Fight force (``getFightForce``) is not ported and is sent as 0; achievement titles, bounty, elite campaign and
achievement lists of other players are sent empty. ``isPay`` answers 0 (no top-ups on this server).
"""

from __future__ import annotations

import html
import math
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import arena, hero, sailboat, user

#: ``UserConf``
BLOOD_PER_BELLY = 50
MAX_EXECUTION = 1800000000
OPEN_HERO_POS_COST_BASE = 50
GOLD_4_RANDOM_GROUP = 100
MSG_MAX_LEN = 30
MAX_TOP = 100
#: ``GroupConf::$GROUP``
GROUPS = (1, 2, 3)


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _positive(raw: Any) -> int:
    num = int(raw)
    if num <= 0:
        raise RpcError("fake", "a positive number is needed")
    return num


# -- purchases and settings -----------------------------------------------------------------------------------------
@rpc("user.buyBloodPackage")
def buy_blood_package(session: Session, num: Any) -> str:
    world, uid, num = session.world, _uid(session), _positive(num)
    medical = sailboat.cabin_level(world, uid, sailboat.MEDICAL_ROOM)
    belly = math.ceil(num / max(medical // 3, BLOOD_PER_BELLY))
    if not user.add_resource(world, uid, "belly_num", -belly):
        raise RpcError("fake", "not enough belly")
    user.add_blood_package(world, uid, num)
    return "ok"


@rpc("user.buyExecution")
def buy_execution(session: Session, num: Any) -> str:
    world, uid, num = session.world, _uid(session), _positive(num)
    if user.current_execution(world, uid) + num > MAX_EXECUTION:
        return "overflow"
    fields = user.get_fields(world, uid, ["vip", "last_buy_execution_time", "last_date_buy_execution_num"])
    offer = world.table("VIP")[int(fields["vip"])]["execution_gold"]
    bought = int(fields["last_date_buy_execution_num"]) if is_same_day(int(fields["last_buy_execution_time"])) else 0
    if num + bought > int(offer["num"]):
        return "overflow"
    if not user.add_resource(world, uid, "gold_num", -int(offer["gold"]) * num):
        raise RpcError("fake", "not enough gold")
    import time

    world.database.update(user.TABLE, {"last_date_buy_execution_num": bought + num,
                                       "last_buy_execution_time": int(time.time())}, [("uid", "=", uid)])
    user.add_execution(world, uid, num)
    return "ok"


@rpc("user.openHeroPos")
def open_hero_pos(session: Session, pos: Any) -> str:
    """Buy the next extra hero place (``ext_hero_pos`` counts from 0)."""
    world, uid, pos = session.world, _uid(session), int(pos)
    va = user._va_user(world, uid)
    if int(va.get("ext_hero_pos", -1)) + 1 != pos:
        raise RpcError("fake", "not the next place")
    if not user.add_resource(world, uid, "gold_num", -(pos + 1) * OPEN_HERO_POS_COST_BASE):
        raise RpcError("fake", "not enough gold")
    va["ext_hero_pos"] = pos
    world.database.update(user.TABLE, {"va_user": va}, [("uid", "=", uid)])
    return "ok"


@rpc("user.buyGemExp")
def buy_gem_exp(session: Session, offer_id: Any) -> str:
    world, uid = session.world, _uid(session)
    offer = world.table("GEM_EXP_GOLD").get(int(offer_id))
    if offer is None:
        raise RpcError("fake", f"no offer {offer_id}")
    if not user.add_resource(world, uid, "gold_num", -int(offer["gold"])):
        raise RpcError("fake", "not enough gold")
    user.add_resource(world, uid, "gem_exp", int(offer["gem_exp"]))
    return "ok"


@rpc("user.showDress")
def show_dress(session: Session, is_show: Any) -> str:
    is_show = int(is_show)
    if is_show not in (0, 1):
        raise RpcError("fake", "0 or 1")
    session.world.database.update(user.TABLE, {"show_dress": is_show}, [("uid", "=", _uid(session))])
    return "ok"


@rpc("user.showVip")
def show_vip(session: Session) -> str:
    return "ok"


@rpc("user.setGroup")
def set_group(session: Session, group_id: Any) -> dict[str, int]:
    """Join a camp once; 0 picks the camp with the fewest characters and gives 100 gold."""
    world, uid, group_id = session.world, _uid(session), int(group_id)
    result = {"group_id": group_id, "gold": 0}
    if int(user.get_fields(world, uid, ["group_id"])["group_id"]) != 0:
        raise RpcError("fake", "already in a camp")
    if group_id == 0:
        conn = world.database.conn
        counts = {g: conn.execute("SELECT COUNT(*) FROM t_user WHERE group_id = ? AND status != 0",
                                  (g,)).fetchone()[0] for g in GROUPS}
        group_id = min(GROUPS, key=lambda g: (counts[g], GROUPS.index(g)))
        result.update(group_id=group_id, gold=GOLD_4_RANDOM_GROUP)
        user.add_resource(world, uid, "gold_num", GOLD_4_RANDOM_GROUP)
    if group_id not in GROUPS:
        raise RpcError("fake", f"no camp {group_id}")
    world.database.update(user.TABLE, {"group_id": group_id}, [("uid", "=", uid)])
    session.values["global.group_id"] = group_id
    return result


@rpc("user.updateMsg")
def update_msg(session: Session, msg: Any) -> str:
    msg = str(msg)
    if len(msg) > MSG_MAX_LEN:
        raise RpcError("fake", "motto too long")
    session.world.database.update(user.TABLE, {"msg": msg}, [("uid", "=", _uid(session))])
    return html.escape(msg, quote=True).replace("&#x27;", "'")


@rpc("user.isPay")
def is_pay(session: Session) -> int:
    return 0


@rpc("user.getUserInfoFromCache")
def get_user_info_from_cache(session: Session) -> str:
    return "err"  # rpcfw's answer


# -- other players --------------------------------------------------------------------------------------------------
def _user(world: World, uid: int, fields: list[str]) -> dict[str, Any]:
    row = world.database.select_one(user.TABLE, fields, [("uid", "=", uid)])
    if row is None:
        raise RpcError("fake", f"no user {uid}")
    return row


def _guild_names(world: World, ids: set[int]) -> dict[int, str]:
    ids.discard(0)
    if not ids:
        return {}
    rows = world.database.select("t_guild", ["guild_id", "name"], [("guild_id", "in", list(ids))])
    return {int(r["guild_id"]): str(r["name"]) for r in rows}


@rpc("user.getSimpleInfo")
def get_simple_info(session: Session, uid: Any) -> dict[str, Any]:
    world, uid = session.world, int(uid)
    row = _user(world, uid, ["utid", "uname"])
    return {"level": user.master_level(world, uid), "utid": int(row["utid"]), "uname": row["uname"]}


@rpc("user.unameToUid")
def uname_to_uid(session: Session, uname: Any) -> int:
    row = session.world.database.select_one(user.TABLE, ["uid"], [("uname", "=", str(uname)), ("status", "!=", 0)])
    return 0 if row is None else int(row["uid"])


@rpc("user.getOtherUserRctHeroes")
def get_other_user_rct_heroes(session: Session, uid: Any) -> dict[str, Any]:
    """Another player's profile: camp, guild, harbour, arena place and recruited heroes."""
    world, uid = session.world, int(uid)
    from . import hero as hero_module
    from . import port

    row = _user(world, uid, ["utid", "uname", "group_id", "guild_id", "atk_value"])
    master = hero_module.master_row(world, uid)
    guild_id = int(row["guild_id"])
    emblem = 0
    if guild_id:
        guild = world.database.select_one("t_guild", ["current_emblem_id"], [("guild_id", "=", guild_id)])
        emblem = int(guild["current_emblem_id"]) if guild else 0
    return {"utid": int(row["utid"]), "uname": row["uname"], "level": int(master["level"]),
            "group_id": int(row["group_id"]), "master_htid": int(master["htid"]), "master_hid": int(master["hid"]),
            "talent_ast_id": 0, "transferNum": int(master["va_hero"].get("master", {}).get("transfer_num", 0)),
            "guild_id": guild_id, "guild_name": _guild_names(world, {guild_id}).get(guild_id, ""),
            "emblemId": emblem, "atk_value": int(row["atk_value"]), "port_id": port.port_of(world, uid),
            "arena_position": _arena_position(world, uid), "reward_level": 0, "title": 0,
            "recruit_heroes": hero_module.get_recruit_heroes(session, uid), "show_achieve": [],
            "cur_elite_copy_id": 0, "archieve_point": 0, "fight_force": 0,
            "seasoul": {"curPalaceBigs": [], "finishedPalaces": []}, "horsedecoration": [],
            "horsedecoration_refresh": [], "cur_formation": 10001, "formation": {"info": [], "attr": []},
            "master_haki_id": 0, "imageDress": 0, "pet_telnet": []}


@rpc("user.getTopUserInfo")
def get_top_user_info(session: Session, uid: Any) -> dict[str, Any]:
    world, uid = session.world, int(uid)
    master = hero.master_row(world, uid)
    va = master["va_hero"]
    result: dict[str, Any] = {
        "title": 0, "armingInfo": hero._item_infos(world, hero._int_keys(va.get("arming", {}))),
        "transferNum": int(va.get("master", {}).get("transfer_num", 0)), "master_htid": int(master["htid"]),
        "fight_force": 0}
    if int(_user(world, uid, ["show_dress"])["show_dress"]):
        result["dress"] = hero._item_infos(world, hero._int_keys(va.get("dress", {})))
    return result


def _arena_position(world: World, uid: int) -> int:
    row = world.database.select_one(arena.TABLE, ["position"], [("uid", "=", uid)])
    return 0 if row is None else int(row["position"])


def _masters(world: World) -> list[tuple[int, int, int]]:
    """(uid, level, upgrade time) of every character's main character."""
    conn = world.database.conn
    rows = conn.execute("SELECT u.uid, h.level, h.upgrade_time FROM t_user u JOIN t_hero h ON h.hid = u.master_hid "
                        "WHERE u.status != 0").fetchall()
    return [(int(u), int(lv), int(t)) for u, lv, t in rows]


def _with_users(world: World, entries: list[dict[str, Any]], fields: list[str]) -> list[dict[str, Any]]:
    uids = [e["uid"] for e in entries]
    users = {int(r["uid"]): r for r in world.database.select(user.TABLE, ["uid", *fields], [("uid", "in", uids)])}
    guilds = _guild_names(world, {int(u["guild_id"]) for u in users.values()})
    for entry in entries:
        info = users.get(entry["uid"], {})
        for field in fields:
            entry[field] = info.get(field)
        entry["guild_name"] = guilds.get(int(info.get("guild_id") or 0), "")
    return entries


@rpc("user.getTop")
def get_top(session: Session, kind: Any, offset: Any, limit: Any) -> list[dict[str, Any]]:
    world, offset, limit = session.world, int(offset), int(limit)
    if limit > MAX_TOP or offset < 0 or offset + limit > 100:
        raise RpcError("fake", "bad range")
    if kind == "level":
        ranked = sorted(_masters(world), key=lambda m: (-m[1], m[2], m[0]))[offset:offset + limit]
        return _with_users(world, [{"uid": u, "level": lv} for u, lv, _ in ranked],
                           ["uname", "utid", "guild_id", "group_id"])
    if kind == "prestige":
        rows = world.database.conn.execute(
            "SELECT uid, prestige_num FROM t_user WHERE uid > 0 AND status != 0 ORDER BY prestige_num DESC, uid "
            "LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        levels = {u: lv for u, lv, _ in _masters(world)}
        entries = [{"uid": int(u), "prestige_num": int(p), "level": levels.get(int(u), 1)} for u, p in rows]
        return _with_users(world, entries, ["uname", "utid", "guild_id", "group_id"])
    if kind == "arena":
        rows = world.database.conn.execute(f"SELECT uid, position FROM {arena.TABLE} ORDER BY position "
                                           "LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        levels = {u: lv for u, lv, _ in _masters(world)}
        entries = [{"uid": int(u), "position": int(p), "level": levels.get(int(u), 1)} for u, p in rows]
        return _with_users(world, entries, ["uname", "utid", "guild_id", "group_id"])
    if kind in ("achieve", "copy"):
        return []  # achievements and campaign rankings are not ported
    raise RpcError("fake", f"no ranking {kind}")


@rpc("user.getSelfOrder")
def get_self_order(session: Session, kind: Any) -> int:
    world, uid = session.world, _uid(session)
    if kind == "level":
        masters = _masters(world)
        me = next(m for m in masters if m[0] == uid)
        return sum(1 for _, lv, t in masters if lv > me[1] or (lv == me[1] and t <= me[2]))
    if kind == "arena":
        return _arena_position(world, uid)
    if kind == "prestige":
        mine = int(user.get_fields(world, uid, ["prestige_num"])["prestige_num"])
        row = world.database.conn.execute(
            "SELECT COUNT(*) FROM t_user WHERE status != 0 AND (prestige_num > ? OR (prestige_num = ? AND uid <= ?))",
            (mine, mine, uid)).fetchone()
        return int(row[0])
    if kind in ("achieve", "copy"):
        return 0
    raise RpcError("fake", f"no ranking {kind}")
