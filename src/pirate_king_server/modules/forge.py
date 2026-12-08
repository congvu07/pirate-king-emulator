"""The forge (``rpcfw/module/forge``): enhancing equipment, and its cooldown.

Enhancing (``reinforce``) raises an equipment's ``reinforce_level`` by one, up to the main character's level (and
200), for the belly of ``REINFORCEFEE[template.reinforce_fee][level + 1]``. Every attempt adds the item's
``reinforce_inc_time`` (default 60 s) to a cooldown; once the cooldown is 600 s or more ahead the forge freezes
until it runs out (or gold clears it: one gold per started minute). An attempt succeeds with the server-wide
probability (83-100 %, drifting every 30 minutes); always while the character is new (switch 11 closed), after
``openMaxProbability``, or when paying gold for the missing percent (``special``, at most 15 gold).

The equipment's stats grow with its level in ``item.arm_stats``.

Ported: ``reinforce``, ``weakening``, ``getReinforceCD``, ``resetReinforceTime``, ``getReinforceProbability``,
``openMaxProbability``, potential refining (``randRefresh``, ``fixedRefresh`` and their ``*Affirm``). Not ported
yet: gems (fuse, enchase, split, compose), potential transfer,
gilding, ship equipment, devil fruits and elements.
"""

from __future__ import annotations

import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from .bag import _failing_returns as bag_failing_returns

TABLE = "t_forge"
FIELDS = ["is_max_probability", "reinforce_time", "reinforce_freeze", "transfer_time", "refresh_reset_time",
          "ptransfer_time", "ptransfer_reset_time"]
#: ``SwitchDef::REINFORCE`` / ``FUNCTION_CHANGE``
SWITCH_REINFORCE, SWITCH_FUNCTION_CHANGE = 2, 11
#: ``ForgeDef`` / ``ForgeConfig``
MAX_PROBABILITY, MIN_PROBABILITY = 100, 50
DIRECTION_MINUS, DIRECTION_PLUS = 0, 1
INIT_PROBABILITY = (83, 95)
RAND_PROBABILITY = (5, 10)
MINUS_PROBABILITY, PLUS_PROBABILITY = 95, 83
REFRESH_PROBABILITY = 1800
RESET_SECOND = 60
MAX_LEVEL = 200
FREEZE_TIME = 600
GOLD_MAX = 15
INC_TIME = 60
WEAKENING_ALLOWED = (1, 10)
FORGE_RESET_DATE, FORGE_RESET_INTERVAL = "04:00:00", 86400
#: ``t_global`` row of the server-wide probability (``value_1`` probability, ``value_2`` direction, ``value_3``
#: next refresh).
GLOBAL_ID, GLOBAL_MODULE = 2, "forge"


def forge_info(world: World, uid: int, now: int | None = None) -> dict[str, Any]:
    """``forgeInfo`` (``getForgeInfo`` + ``resetTime``): the row, created on first use; the daily transfer count
    and an expired cooldown are reset."""
    now = int(time.time()) if now is None else now
    db = world.database
    row = db.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        row = {f: 0 for f in FIELDS}
        db.insert(TABLE, {"uid": uid, **row})
    values: dict[str, int] = {}
    if int(row["refresh_reset_time"]) < now:
        values["transfer_time"] = 0
        values["refresh_reset_time"] = _next_reset(int(row["refresh_reset_time"]), now)
    if 0 != int(row["reinforce_time"]) < now:
        values.update(reinforce_time=0, reinforce_freeze=0)
    if values:
        db.update(TABLE, values, [("uid", "=", uid)])
        row.update(values)
    return row


def _next_reset(reset: int, now: int) -> int:
    """``getRefreshResetTime``: the next 04:00 after now."""
    if reset == 0:
        reset = int(time.mktime(time.strptime(time.strftime("%Y-%m-%d ", time.localtime(now)) + FORGE_RESET_DATE,
                                              "%Y-%m-%d %H:%M:%S")))
    if reset <= now:
        reset += ((now - reset) // FORGE_RESET_INTERVAL + 1) * FORGE_RESET_INTERVAL
    return reset


def probability(world: World, now: int | None = None, rng: random.Random | None = None) -> tuple[int, int]:
    """The server-wide probability and its direction (``refreshReinforceProbability``). rpcfw changed it with a
    timer every 30 minutes and pushed ``re.forge.getReinforceProbability`` to everyone; here it is changed when read
    after its time (one step, as the timer would after a pause). 🧪 no broadcast."""
    now = int(time.time()) if now is None else now
    rng = rng or random.Random()
    db = world.database
    row = db.select_one("t_global", ["value_1", "value_2", "value_3"], [("sq_id", "=", GLOBAL_ID)])
    if row is not None and int(row["value_3"] or 0) > now:
        return int(row["value_1"]), int(row["value_2"])
    if row is None or row["value_1"] is None:
        value, direction = rng.randint(*INIT_PROBABILITY), rng.randint(DIRECTION_MINUS, DIRECTION_PLUS)
    else:
        value, direction = int(row["value_1"]), int(row["value_2"])
        step = rng.randint(*RAND_PROBABILITY)
        value = min(value + step, MAX_PROBABILITY) if direction else max(value - step, MIN_PROBABILITY)
    if value >= MINUS_PROBABILITY:
        direction = DIRECTION_MINUS
    if value <= PLUS_PROBABILITY:
        direction = DIRECTION_PLUS
    refresh = now + REFRESH_PROBABILITY
    refresh -= refresh % REFRESH_PROBABILITY
    values = {"value_1": value, "value_2": direction, "value_3": refresh}
    if row is None:
        db.insert("t_global", {"sq_id": GLOBAL_ID, "module_name": GLOBAL_MODULE, **values})
    else:
        db.update("t_global", values, [("sq_id", "=", GLOBAL_ID)])
    return value, direction


def item_belongs_to(world: World, uid: int, item_id: int) -> bool:
    """``EnUser::itemBelongTo``: in the bag, or worn by a recruited hero (arming, dress, jewelry, devil fruit)."""
    from . import bag, hero

    if bag.Bag(world, uid).grid_id(item_id):
        return True
    for row in hero.recruited(world, uid).values():
        va = row["va_hero"]
        for kind in ("arming", "dress", "jewelry", "daimonApple"):
            slots = va.get(kind) or {}
            if item_id in {int(v or 0) for v in (slots.values() if isinstance(slots, dict) else slots)}:
                return True
    return False


def _arm(world: World, uid: int, item_id: int) -> dict[str, Any] | None:
    from . import item

    if not item_belongs_to(world, uid, item_id):
        return None
    row = item.get(world, item_id)
    if row is None or item.item_type(world, int(row["item_template_id"])) != item.ARM:
        return None
    return row


def _fees(world: World, template_id: int) -> Any:
    """``ArmItem::reinforceReq``."""
    from . import item

    fee_id = int(item.attr(world, template_id, "reinforce_fee") or 0)
    fees = world.table("REINFORCEFEE").get(fee_id)
    if not fees:
        raise RpcError("config", f"invalid reinforce fee id {fee_id}")
    return fees


def reinforce(world: World, uid: int, item_id: int, special: bool, now: int | None = None,
              rng: random.Random | None = None) -> dict[str, Any] | list[Any]:
    """``Forge::reinforce``. An empty list when refused, as rpcfw answered."""
    from . import bag, item, switch, task, user

    now = int(time.time()) if now is None else now
    rng = rng or random.Random()
    info = forge_info(world, uid, now)
    if not switch.is_open(world, uid, SWITCH_REINFORCE):
        return []
    row = _arm(world, uid, item_id)
    if row is None or int(info["reinforce_freeze"]) == 1:
        return []
    text = dict(row["va_item_text"] or {})
    level = int(text.get("reinforce_level") or 0)
    if level >= user.master_level(world, uid) or level >= MAX_LEVEL:
        return []
    template_id = int(row["item_template_id"])
    fee = _fees(world, template_id)[level + 1]
    with world.database.transaction():
        if not user.add_resource(world, uid, "belly_num", -int(fee.get("reinforce_fee_belly") or 0)):
            return []
        chance, _ = probability(world, now, rng)
        if not switch.is_open(world, uid, SWITCH_FUNCTION_CHANGE) or int(info["is_max_probability"]):
            chance = MAX_PROBABILITY
        if special:
            gold = min(MAX_PROBABILITY - chance, GOLD_MAX)
            chance = MAX_PROBABILITY
            if gold > 0 and not user.add_resource(world, uid, "gold_num", -gold):
                raise _Refused
        # rpcfw's check for the fee's items (``!isset(x) && !empty(x)``) is never true: they are never taken.
        success = rng.randint(0, MAX_PROBABILITY) <= chance
        if success:
            text["reinforce_level"] = level + 1
            item.set_text(world, item_id, text)
        inc = int(item.attr(world, template_id, "reinforce_inc_time") or 0) or INC_TIME
        until = (int(info["reinforce_time"]) or now) + inc
        values = {"reinforce_time": until}
        if until - now >= FREEZE_TIME:
            values["reinforce_freeze"] = 1
        world.database.update(TABLE, values, [("uid", "=", uid)])
        task.notify_operate(world, uid, task.OPERATE_REINFORCE)
        from . import daytask

        daytask.notify(world, uid, daytask.REINFORCE)
    # Not ported: activity, festival points, achievements.
    # rpcfw answers with the cooldown read before this attempt (its m_info is not updated).
    return {"reinforce_success": success, "reinforce_time": int(info["reinforce_time"]),
            "reinforce_freeze": int(info["reinforce_freeze"]), "reinforce_items": bag.Bag(world, uid).update()}


class _Refused(Exception):
    pass


@rpc("forge.reinforce")
def rpc_reinforce(session: Session, item_id: Any, special: Any = False) -> Any:
    assert session.uid is not None
    try:
        return reinforce(session.world, session.uid, int(item_id), bool(special))
    except _Refused:
        return []


@rpc("forge.weakening")
def weakening(session: Session, item_id: Any, level: Any) -> bool | list[Any]:
    """Lower an equipment's level by 1 or 10, getting back the belly those levels cost."""
    from . import item, user

    world, uid = session.world, session.uid
    assert uid is not None
    item_id, level = int(item_id), int(level)
    if not item_belongs_to(world, uid, item_id):
        return []
    row = _arm(world, uid, item_id)
    if row is None or level not in WEAKENING_ALLOWED:
        return False
    text = dict(row["va_item_text"] or {})
    current = int(text.get("reinforce_level") or 0)
    if current == 0 or current - level < 0:
        return False
    fees = _fees(world, int(row["item_template_id"]))
    belly = sum(int(fees[current - i].get("reinforce_fee_belly") or 0) for i in range(level))
    with world.database.transaction():
        text["reinforce_level"] = current - level
        item.set_text(world, item_id, text)
        if not user.add_resource(world, uid, "belly_num", belly):
            raise RpcError("fake", "belly")
    return True


@rpc("forge.getReinforceCD")
def get_reinforce_cd(session: Session) -> dict[str, int]:
    assert session.uid is not None
    info = forge_info(session.world, session.uid)
    return {"reinforce_time": int(info["reinforce_time"]), "reinforce_freeze": int(info["reinforce_freeze"])}


@rpc("forge.resetReinforceTime")
def reset_reinforce_time(session: Session) -> int | bool:
    """Clear the cooldown: one gold per started minute left."""
    from . import user

    world, uid = session.world, session.uid
    assert uid is not None
    now = int(time.time())
    info = forge_info(world, uid, now)
    if int(info["reinforce_time"]) < now:
        return False
    gold = -(-(int(info["reinforce_time"]) - now) // RESET_SECOND)
    with world.database.transaction():
        if not user.add_resource(world, uid, "gold_num", -gold):
            return False
        world.database.update(TABLE, {"reinforce_time": 0, "reinforce_freeze": 0}, [("uid", "=", uid)])
    return gold


@rpc("forge.getReinforceProbability")
def get_reinforce_probability(session: Session) -> dict[str, int]:
    assert session.uid is not None
    info = forge_info(session.world, session.uid)
    value, direction = probability(session.world)
    return {"reinforce_probability": value, "reinforce_direction": direction,
            "is_max_probability": int(info["is_max_probability"])}


@rpc("forge.openMaxProbability")
def open_max_probability(session: Session) -> bool:
    """Every enhancement succeeds from now on, for the VIP level's ``reinforce_100_open`` gold."""
    from . import user

    world, uid = session.world, session.uid
    assert uid is not None
    info = forge_info(world, uid)
    if int(info["is_max_probability"]) == 1:
        raise RpcError("fake", "already at the maximum probability")
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    data = world.table("VIP").get(vip)
    if data is None or "reinforce_100_open" not in data:
        raise RpcError("fake", f"no reinforce_100_open for vip {vip}")
    gold = int(data["reinforce_100_open"] or 0)
    if not gold:
        return False
    with world.database.transaction():
        if not user.add_resource(world, uid, "gold_num", -gold):
            return False
        world.database.update(TABLE, {"is_max_probability": 1}, [("uid", "=", uid)])
    return True


# -- potential refining (``randRefresh`` / ``fixedRefresh``) ---------------------------------------------------------
#: ``SwitchDef::ARM_REFRESH``; ``TaskOperateType::ARM_REFRESH``; ``ForgeConfig::ARM_RAND_REFRESH_POTENTIALITY``
SWITCH_ARM_REFRESH, OPERATE_ARM_REFRESH, RAND_REFRESH_GOLD = 35, 25, 10
#: ``ForgeDef::FIXED_REFRESH_TYPE_*`` (normal for belly; bronze, silver, gold for gold by VIP level)
FIXED_NORMAL, FIXED_BRONZE, FIXED_SILVER, FIXED_GOLD = 1, 2, 3, 4
POTENTIAL, RAND_REFRESH, FIXED_REFRESH = "potentiality", "potentiality_rand_refresh", "potentiality_fixed_refresh"


def _refresh_arm(world: World, uid: int, item_id: Any) -> dict[str, Any] | None:
    from . import switch

    if not switch.is_open(world, uid, SWITCH_ARM_REFRESH):
        return None
    return _arm(world, uid, int(item_id))


def _refreshed(world: World, uid: int, row: dict[str, Any], fixed: bool, kind: int) -> dict[int, int]:
    """``ArmItem::refresh``: roll new potentials beside the current ones (kept until confirmed)."""
    from . import daytask, item, task

    template_id = int(row["item_template_id"])
    pot_id = int(item.attr(world, template_id, "random_potentiality_id") or 0)
    text = dict(row["va_item_text"] or {})
    pot = world.table("POTENTIALITY").get(pot_id)
    rolled: dict[int, int] = {}
    if not fixed and int(item.attr(world, template_id, "random_refresh_potentiality_able") or 0) == 1:
        text[RAND_REFRESH] = item._rand_potentiality(world, pot_id)
        text[FIXED_REFRESH] = text.get(POTENTIAL, {})
        rolled = {int(a): int(v) for a, v in text[RAND_REFRESH].items()}
    elif fixed and pot is not None and int(item.attr(world, template_id, "fixed_refresh_potentiality_able") or 0) == 1:
        rule = (pot.get("potentiality_refresh_type") or {}).get(kind)
        if rule is None:
            raise RpcError("fake", f"no refresh type {kind}")
        add, modify = int(rule["potentiality_value_add"]), int(rule["potentiality_value_modify"])
        for attr_id, value in (text.get(POTENTIAL) or {}).items():
            if int(attr_id) not in pot["potentiality_list"]:
                raise RpcError("config", f"invalid attr_id {attr_id}")
            value = int(value) + random.randint(add - modify, add + modify)
            rolled[int(attr_id)] = max(min(int(rule["potentiality_value_upper"]), value),
                                       int(pot["potentiality_value_lower"]))
        text[FIXED_REFRESH] = rolled
    else:
        raise RpcError("fake", "this equipment cannot be refined")
    item.set_text(world, int(row["item_id"]), text)
    daytask.notify(world, uid, daytask.REFRESH_EQUIP)
    task.notify_operate(world, uid, OPERATE_ARM_REFRESH)
    return {int(a): item._potentiality_value(world, pot_id, int(a), int(v)) for a, v in rolled.items()}


@rpc("forge.randRefresh")
def rand_refresh(session: Session, item_id: Any, special: Any = 0) -> dict[str, Any]:
    """Re-roll an equipment's potentials at random: its ``random_refresh_belly``, or 10 gold."""
    from . import item, user

    world, uid = session.world, session.uid
    assert uid is not None
    row = _refresh_arm(world, uid, item_id)
    if row is None:
        return {"refresh_success": False}
    if not int(special):
        cost = ("belly_num", int(item.attr(world, int(row["item_template_id"]), "random_refresh_belly") or 0))
    else:
        cost = ("gold_num", RAND_REFRESH_GOLD)
    if not user.add_resource(world, uid, cost[0], -cost[1]):
        return {"refresh_success": False}
    return {"refresh_success": True, "potentiality": _refreshed(world, uid, row, False, 0)}


@rpc("forge.fixedRefresh")
def fixed_refresh(session: Session, item_id: Any, kind: Any) -> dict[str, Any]:
    """Nudge each potential up or down (normal for belly; bronze, silver, gold for gold by VIP level)."""
    from . import item, user

    world, uid, kind = session.world, session.uid, int(kind)
    assert uid is not None
    row = _refresh_arm(world, uid, item_id)
    if row is None or kind not in (FIXED_NORMAL, FIXED_BRONZE, FIXED_SILVER, FIXED_GOLD):
        return {"refresh_success": False}
    if kind == FIXED_NORMAL:
        cost = ("belly_num", int(item.attr(world, int(row["item_template_id"]), "fixed_refresh_belly") or 0))
    else:
        vip = int(user.get_fields(world, uid, ["vip"])["vip"])
        prices = world.table("VIP")[vip].get("refresh_potentiality") or {}
        if kind not in prices:
            raise RpcError("fake", f"refresh type {kind} not offered at VIP {vip}")
        if not int(prices[kind]):
            return {"refresh_success": False}
        cost = ("gold_num", int(prices[kind]))
    if not user.add_resource(world, uid, cost[0], -cost[1]):
        return {"refresh_success": False}
    return {"refresh_success": True, "potentiality": _refreshed(world, uid, row, True, kind)}


def _affirm(session: Session, item_id: Any, key: str) -> bool:
    """``ArmItem::refreshAffirm``: keep the rolled potentials."""
    from . import item

    assert session.uid is not None
    row = _refresh_arm(session.world, session.uid, item_id)
    if row is None:
        return False
    text = dict(row["va_item_text"] or {})
    if key not in text:
        return False
    text[POTENTIAL] = text.pop(key)
    if key == RAND_REFRESH:
        text.pop(FIXED_REFRESH, None)
    item.set_text(session.world, int(row["item_id"]), text)
    return True


@rpc("forge.randRefreshAffirm")
def rand_refresh_affirm(session: Session, item_id: Any) -> bool:
    return _affirm(session, item_id, RAND_REFRESH)


@rpc("forge.fixedRefreshAffirm")
def fixed_refresh_affirm(session: Session, item_id: Any) -> bool:
    return _affirm(session, item_id, FIXED_REFRESH)


# -- moving enhancement between equipment (``Forge::getTransferInfo``, ``transfer``) ----------------------------------
#: ``ForgeConfig::ARM_TRANSFER_GOLD_PRETIME`` / ``ARM_TRANSFER_MAX_GOLD``
TRANSFER_GOLD_PER_TIME, TRANSFER_MAX_GOLD = 10, 100


@rpc("forge.getTransferInfo")
def get_transfer_info(session: Session) -> dict[str, int]:
    assert session.uid is not None
    info = forge_info(session.world, session.uid)
    return {"transfer_time": int(info["transfer_time"]), "transfer_max_gold": TRANSFER_MAX_GOLD,
            "transfer_inc_gold": TRANSFER_GOLD_PER_TIME}


@rpc("forge.transfer")
@bag_failing_returns(list)
def transfer(session: Session, item_id: Any, target_item_id: Any, transfer_gem: Any = False) -> Any:
    """Move an equipment's enhancement to another of the same or the next quality: the source's enhancement belly
    buys the target's levels from 0 (up to the character's level), the source drops to 0. The gems can follow
    into the target's open holes. Needs ``VIP.arm_transfer_open``; costs 10 gold × today's transfers (at most 100).
    """
    from . import bag, item, switch, user

    world, uid = session.world, session.uid
    assert uid is not None
    item_id, target_id = int(item_id), int(target_item_id)
    if not switch.is_open(world, uid, SWITCH_REINFORCE) or item_id == target_id:
        return []
    source, target = _arm(world, uid, item_id), _arm(world, uid, target_id)
    if source is None or target is None:
        return []
    quality = int(item.attr(world, int(source["item_template_id"]), "item_quality"))
    target_quality = int(item.attr(world, int(target["item_template_id"]), "item_quality"))
    if target_quality not in (quality, quality + 1):
        return []
    text, target_text = dict(source["va_item_text"] or {}), dict(target["va_item_text"] or {})
    level, target_level = int(text.get("reinforce_level") or 0), int(target_text.get("reinforce_level") or 0)
    if level < target_level:
        return []
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    if not world.table("VIP")[vip].get("arm_transfer_open"):
        return []
    times = int(forge_info(world, uid)["transfer_time"])
    if not user.add_resource(world, uid, "gold_num", -min(times * TRANSFER_GOLD_PER_TIME, TRANSFER_MAX_GOLD)):
        return []
    fees = _fees(world, int(source["item_template_id"]))
    belly = sum(int(fees[i].get("reinforce_fee_belly") or 0) for i in range(level, 0, -1))
    target_fees = _fees(world, int(target["item_template_id"]))
    master_level, new_level = user.master_level(world, uid), 0
    for _ in range(MAX_LEVEL):
        belly -= int(target_fees[new_level + 1].get("reinforce_fee_belly") or 0)
        if new_level >= MAX_LEVEL or new_level >= master_level or belly < 0:
            break
        new_level += 1
    target_text["reinforce_level"], text["reinforce_level"] = new_level, 0
    if transfer_gem:
        holes = {int(k): int(v or 0) for k, v in dict(target_text.get("arm_enchanse") or {}).items()}
        req = dict(item.attr(world, int(target["item_template_id"]), "enchase_req") or {})
        for gem_id in [int(v or 0) for v in dict(text.get("arm_enchanse") or {}).values()]:
            if not gem_id:
                continue
            free = next((int(h) for h, need in req.items() if int(need) <= new_level and not holes.get(int(h))),
                        None)
            if free is None or item.get(world, gem_id) is None:
                raise bag._Failed
            holes[free] = gem_id
        target_text["arm_enchanse"] = holes
        text["arm_enchanse"] = {}
    item.set_text(world, item_id, text)
    item.set_text(world, target_id, target_text)
    world.database.update(TABLE, {"transfer_time": times + 1}, [("uid", "=", uid)])
    rows = [item.get(world, i) for i in (item_id, target_id)]
    return {int(r["item_id"]): item.info(world, r) for r in rows if r is not None}


# -- moving potential between red equipment (``Forge::getPotentialityTransfer``, ``potentialityTransfer``) -----------
#: ``ForgeDef::POTENTIALITY_TRANSFER_TYPE_*``; ``ItemDef::ITEM_QUALITY_RED``; the weekly reset interval
PTRANSFER_GOLD, PTRANSFER_ITEM, PTRANSFER_FREE = 1, 2, 3
QUALITY_RED = 5
PTRANSFER_RESET_INTERVAL = 604800


def _ptransfer_info(world: World, uid: int) -> dict[str, Any]:
    """``forgeInfo``'s weekly part: free potential transfers come back every Monday 04:00."""
    row = forge_info(world, uid)
    now = int(time.time())
    reset = int(row["ptransfer_reset_time"])
    if reset < now:
        if reset == 0:
            today = time.strptime(time.strftime("%Y-%m-%d ", time.localtime(now)) + FORGE_RESET_DATE,
                                  "%Y-%m-%d %H:%M:%S")
            reset = int(time.mktime(today)) + (7 - today.tm_wday) * 86400  # PHP: (7 - date("N") + 1) days
        while reset <= now:
            reset += PTRANSFER_RESET_INTERVAL
        row.update(ptransfer_time=0, ptransfer_reset_time=reset)
        world.database.update(TABLE, {"ptransfer_time": 0, "ptransfer_reset_time": reset}, [("uid", "=", uid)])
    return row


@rpc("forge.getPotentialityTransfer")
def get_potentiality_transfer(session: Session) -> dict[str, int]:
    assert session.uid is not None
    row = _ptransfer_info(session.world, session.uid)
    return {"potentiality_free_time": int(row["ptransfer_time"]),
            "potentiality_refresh_time": int(row["ptransfer_reset_time"])}


@rpc("forge.potentialityTransfer")
@bag_failing_returns(lambda: {"transfer_success": False})
def potentiality_transfer(session: Session, src_item_id: Any, target_item_id: Any, kind: Any) -> dict[str, Any]:
    """Move a red (or better) equipment's potential to another of no lower quality: each attribute the target's
    potential also has keeps its value. Paid with ``VIP.potentiality_transfer``: gold, its item, or the week's free
    transfers."""
    from . import bag, item, user

    world, uid, kind = session.world, session.uid, int(kind)
    assert uid is not None
    refused = {"transfer_success": False}
    src_id, target_id = int(src_item_id), int(target_item_id)
    if kind not in (PTRANSFER_GOLD, PTRANSFER_ITEM, PTRANSFER_FREE) or src_id == target_id:
        return refused
    source, target = _arm(world, uid, src_id), _arm(world, uid, target_id)
    if source is None or target is None:
        return refused
    src_tpl, target_tpl = int(source["item_template_id"]), int(target["item_template_id"])
    src_quality, target_quality = (int(item.attr(world, t, "item_quality")) for t in (src_tpl, target_tpl))
    if src_quality > target_quality or src_quality < QUALITY_RED:
        return refused
    if not all(int(item.attr(world, t, "random_refresh_potentiality_able") or 0) for t in (src_tpl, target_tpl)):
        return refused
    src_text, target_text = dict(source["va_item_text"] or {}), dict(target["va_item_text"] or {})
    potential = {int(k): v for k, v in dict(src_text.get(POTENTIAL) or {}).items()}
    if not potential:
        return refused
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    req = world.table("VIP")[vip]["potentiality_transfer"]
    the_bag = bag.Bag(world, uid)
    if kind == PTRANSFER_GOLD:
        if not user.add_resource(world, uid, "gold_num", -int(req["gold"])):
            return refused
    elif kind == PTRANSFER_ITEM:
        if not the_bag.delete_by_template(int(req["item_id"]), 1):
            return refused
    else:
        info = _ptransfer_info(world, uid)
        if int(info["ptransfer_time"]) >= int(req["free_ptransfer_time"]):
            return refused
        world.database.update(TABLE, {"ptransfer_time": int(info["ptransfer_time"]) + 1}, [("uid", "=", uid)])
    pots = world.table("POTENTIALITY")
    src_list = pots[int(item.attr(world, src_tpl, "random_potentiality_id"))]["potentiality_list"]
    target_list = pots[int(item.attr(world, target_tpl, "random_potentiality_id"))]["potentiality_list"]
    moved: dict[int, Any] = {}
    for attr_id, value in potential.items():
        if attr_id in target_list:
            if src_list[attr_id]["potentiality_attr_value"] != target_list[attr_id]["potentiality_attr_value"]:
                raise RpcError("config", f"potential attribute {attr_id} differs between the two items")
            moved[attr_id] = value
    src_text[POTENTIAL] = {}
    target_text[POTENTIAL] = moved
    for text in (src_text, target_text):
        text.pop(RAND_REFRESH, None)
        text.pop(FIXED_REFRESH, None)
    item.set_text(world, src_id, src_text)
    item.set_text(world, target_id, target_text)
    rows = [item.get(world, i) for i in (src_id, target_id)]
    return {"transfer_success": True, "items": {int(r["item_id"]): item.info(world, r) for r in rows if r},
            "bag_info": the_bag.update() if kind == PTRANSFER_ITEM else []}
