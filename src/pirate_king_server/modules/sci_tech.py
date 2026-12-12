"""Research (``rpcfw/module/sciTech``): the main ship's research room.

Once switch 12 is open the character has a research record. Technologies (``TECH``) open when the research room
opens or the main character levels up (each has an ``open_lv``); each level costs experience (``ST_LV``, by the
technology's ``cost_id``) and needs a research-room level, and puts its ``time`` on the research cooldown. While the
cooldown is running nothing can be researched; with credit mode (bought once for ``VIP.st_cd_gold``) research may
go on until the cooldown reaches 24 hours (🧪 4 in rpcfw), and it never goes past 24 hours (🧪, asked for, as the
ship's building queues). One gold per started 5 minutes clears it. Researched levels add
``level × attrLv`` to every hero's attribute ``attrID`` in battle (``battle/bonuses.science``), and technology 10001
sets which ship skills may be equipped.
"""

from __future__ import annotations

import math
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import switch, task, user

TABLE = "t_sci_tech"
FIELDS = ["uid", "cd_time", "cd_status", "open_credit_mode", "va_st_info"]
#: ``SwitchDef::RESEARCH``; ``TaskOperateType::UPGRADE_SCI``
SWITCH_RESEARCH, OPERATE_UPGRADE_SCI = 12, 9
#: ``SailboatConf``
BUILDING_FREE, BUILDING_BUSY = "F", "B"
#: 🧪 rpcfw: 14400 (credit mode closed research at 4 hours ahead). Asked for: 24 hours, which is also the cap.
BUILDING_MAX_TIME, ST_COIN_TIME = 86400, 300
CD_CAP = 86400
#: ``SailboatDef::SCI_TECH_ID``
SCI_TECH_ROOM = 6


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _techs(row: dict[str, Any]) -> dict[int, dict[str, int]]:
    va = row["va_st_info"] or {}
    return {int(k): {"id": int(v["id"]), "lv": int(v["lv"])} for k, v in (va.get("st_id_lv") or {}).items()}


def load(world: World, uid: int) -> dict[str, Any] | None:
    """``MySciTech::__construct``: the research record, made once research is open; None before that."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        if not switch.is_open(world, uid, SWITCH_RESEARCH):
            return None
        world.database.insert(TABLE, {"uid": uid, "cd_time": 0, "cd_status": BUILDING_FREE, "open_credit_mode": 0,
                                      "va_st_info": {"st_id_lv": {}}, "status": 1})
        row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
        assert row is not None
    row["st_id_lv"] = _techs(row)
    return row


def save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {"cd_time": row["cd_time"], "cd_status": row["cd_status"],
                                  "open_credit_mode": row["open_credit_mode"],
                                  "va_st_info": {"st_id_lv": row["st_id_lv"]}}, [("uid", "=", row["uid"])])


def tech_level(world: World, uid: int, tech_id: int) -> int | None:
    """``SciTechLogic::getSciTechLvByID``: None while the technology is not open."""
    row = load(world, uid)
    if row is None or tech_id not in row["st_id_lv"]:
        return None
    return int(row["st_id_lv"][tech_id]["lv"])


def _cd(row: dict[str, Any], now: int) -> dict[str, Any]:
    """``MySciTech::getCdEndTime``: frees the room when the cooldown has run out."""
    row["cd_time"] = min(int(row["cd_time"]), now + CD_CAP)  # stored longer waits too (🧪 cap)
    if int(row["cd_time"]) <= now and row["cd_status"] != BUILDING_FREE:
        row.update(cd_status=BUILDING_FREE, cd_time=now)
    return {"cd_time": int(row["cd_time"]), "credit": int(row["open_credit_mode"]), "cd_status": row["cd_status"]}


def open_new(world: World, uid: int, level: int) -> None:
    """``SciTechLogic::openNewSciTech``: open every technology whose ``open_lv`` is reached."""
    row = load(world, uid)
    if row is None:
        return
    for tech_id, tech in world.table("TECH").items():
        if "open_lv" in tech and int(tech["open_lv"]) <= level and int(tech_id) not in row["st_id_lv"]:
            row["st_id_lv"][int(tech_id)] = {"id": int(tech_id), "lv": 0}
    save(world, row)


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("sciTech.getCdEndTime")
def get_cd_end_time(session: Session) -> str | dict[str, Any]:
    row = load(session.world, _uid(session))
    if row is None:
        return "err"
    return _cd(row, int(time.time()))


@rpc("sciTech.getAllSciTechLv")
def get_all_sci_tech_lv(session: Session) -> Any:
    row = load(session.world, _uid(session))
    return row["st_id_lv"] if row else []


@rpc("sciTech.getAllSciTechLvByUid")
def get_all_sci_tech_lv_by_uid(session: Session, uid: Any) -> Any:
    other = int(uid)
    if other == session.uid:
        return get_all_sci_tech_lv(session)
    row = session.world.database.select_one(TABLE, FIELDS, [("uid", "=", other)])
    return _techs(row) if row else []


@rpc("sciTech.plusSciTechLv")
def plus_sci_tech_lv(session: Session, st_id: Any) -> str | dict[str, Any]:
    """Research one more level of a technology."""
    from . import sailboat

    world, uid, tech_id = session.world, _uid(session), int(st_id)
    row = load(world, uid)
    if row is None:
        raise RpcError("fake", "research is not open")
    now = int(time.time())
    if _cd(row, now)["cd_status"] == BUILDING_BUSY:
        return "err"
    tech = world.table("TECH").get(tech_id)
    if not tech or not tech.get("cost_id"):
        raise RpcError("fake", f"no technology {tech_id}")
    # 🧪 rpcfw charged for a technology not yet open (without raising it) and let one past its last level through
    # with no cost; both are refused here.
    if tech_id not in row["st_id_lv"]:
        raise RpcError("fake", f"technology {tech_id} is not open")
    cost = world.table("ST_LV")[int(tech["cost_id"])].get(row["st_id_lv"][tech_id]["lv"] + 1)
    if cost is None:
        raise RpcError("fake", f"technology {tech_id} is at its last level")
    if sailboat.cabin_level(world, uid, SCI_TECH_ROOM) < int(cost["cabin_lv"]):
        raise RpcError("fake", "research room level too low")
    if not user.add_resource(world, uid, "experience_num", -int(cost["experience"])):
        raise RpcError("fake", "not enough experience")
    row["st_id_lv"][tech_id]["lv"] += 1
    # MySciTech::addCdTime
    freeze = now + (BUILDING_MAX_TIME if int(row["open_credit_mode"]) == 1 else 0)
    row["cd_time"] = min(max(int(row["cd_time"]), now) + int(cost["time"]), now + CD_CAP)
    if row["cd_time"] >= freeze:
        row["cd_status"] = BUILDING_BUSY
    save(world, row)
    task.notify_operate(world, uid, OPERATE_UPGRADE_SCI)
    return {"cd_time": row["cd_time"], "credit": int(row["open_credit_mode"]), "cd_status": row["cd_status"]}


@rpc("sciTech.clearCdTimeByGold")
def clear_cd_time_by_gold(session: Session) -> str | int:
    """End the cooldown: one gold per started 5 minutes left."""
    world, uid = session.world, _uid(session)
    row = load(world, uid)
    if row is None:
        raise RpcError("fake", "research is not open")
    now = int(time.time())
    _cd(row, now)
    gold = math.ceil(max(int(row["cd_time"]) - now, 0) / ST_COIN_TIME)
    if not user.add_resource(world, uid, "gold_num", -gold):
        return "err"
    row.update(cd_status=BUILDING_FREE, cd_time=now)
    save(world, row)
    return gold


@rpc("sciTech.openCreditMode")
def open_credit_mode(session: Session) -> str:
    """Buy credit mode (once): research may go on until the cooldown reaches 4 hours."""
    world, uid = session.world, _uid(session)
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    gold = int(world.table("VIP")[vip].get("st_cd_gold") or 0)
    if not gold:
        raise RpcError("fake", "credit mode is not offered at this VIP level")
    row = load(world, uid)
    if row is None:
        raise RpcError("fake", "research is not open")
    if int(row["open_credit_mode"]) == 1:
        return "ok"
    if not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "not enough gold")
    row["open_credit_mode"] = 1
    save(world, row)
    return "ok"
