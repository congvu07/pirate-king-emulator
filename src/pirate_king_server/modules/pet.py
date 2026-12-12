"""Pets (``rpcfw/module/pet``: ``Pet``, ``PetLogic``, ``MyPet``, ``EnPet``): the pet room of the ship.

The ``t_pet`` row holds the slots, the rapid-training cooldown, the equipped pet (``cur_pet``) and every pet in
``va_pet_info`` (id → level, experience, training start, comprehension points, skills, growth, aptitudes...).

* Pets hatch from eggs (``bag.useItem``, ``petEggType`` 1; type 0 hatches a co-pet, another module): they need the
  pet cabin and a free pet slot.
* Training: a training pet gains ``minutes × pet cabin level × exp_coefficient`` experience, counted whenever the
  pets are read, up to the character's level. Every ``kown_point_per_lv`` levels give a comprehension point. Rapid
  training costs ``rapid_res_base × cabin level`` (belly, experience, gold) and adds cooldown; the gold version costs
  ``(times today × rapid_gold_up + rapid_gold_base) × 10`` gold for ten times the experience.
* Comprehension (``understand``) spends a point: by weight it opens a skill slot, learns a skill into an empty slot,
  or raises a learnt skill. Locked skills (gold per lock, by VIP) survive a reset (by the pet's egg or gold).
* Feeding fish adds growth experience; with enough growth and level the pet evolves (``PET_EVOLUTION``). Aptitude
  fish roll new aptitudes, kept by ``commitRefresh``. Transfer moves experience, growth and aptitudes to another pet.
* The equipped pet's skills and aptitudes count in battle (``battle/bonuses.pet``).

🧪 Differences from rpcfw (bugs that gave things away or hung): ``addPetSkill`` needs the items it uses up;
``upTalentSkill`` needs its items (rpcfw's check ended in a stray ``;``); ``understand`` cannot hang when every skill
is learnt; ``feedingOnce`` / ``refreshQualifications`` need a fish; warehouse moves need an existing pet; evolution
during a transfer stops at the last form. The equipped pet walks in town (``city.change_pet``). Pet kinds and
skills count for achievements. Not ported: the pet collection and its prizes (empty in rpcfw).
"""

from __future__ import annotations

import math
import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import bag, item, sailboat, switch, task, user

TABLE = "t_pet"
FIELDS = ["uid", "cd_time", "cd_status", "pet_slots", "train_slots", "warehouse_slots", "rapid_times", "rapid_date",
          "cur_pet", "va_pet_info"]
#: ``PetConf``
REFRESH_TIME = 14400
RAPID_MAX_TIME = 7200
RAPID_BUSY, RAPID_FREE = "B", "F"
RESET_GOLD_PER, RESET_GOLD_INIT = 1, 1
RAPID_GOLD_RATIO = 10
#: ``PetDef``
LOCK, UNLOCK = 1, 0
IN_WAREHOUSE, OUT_WAREHOUSE = 1, 0
PERCENT = 10000
TRANSFER_GOLD, TRANSFER_ITEM = 0, 1
ATTRS = ("pow", "sen", "int", "phy")
#: ``SwitchDef::PET``; ``TaskOperateType::PET_TRAIN``
SWITCH_PET = 16
OPERATE_PET_TRAIN = 10
ADVANCE_TRANSFER_ITEM = 120038
DEGENERATE_GOLD, DEGENERATE_MAX_GROWTH = 10, 5


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _cfg(world: World, tid: int) -> Any:
    return world.table("PET")[int(tid)]


def _room(world: World) -> Any:
    return world.table("PET_ROOM")


def _fix_pet(pet: dict[str, Any]) -> dict[str, Any]:
    """``EnPet::fixUserPetInfo`` for one pet, with the numbers and keys normalised."""
    for key in ("id", "tid", "lv", "exp", "train_start_time", "know_points", "in_warehouse", "grow_up_exp",
                "grow_up_lv", "talent_lv", "talent_lose_times"):
        pet[key] = int(pet.get(key) or 0)
    pet["talent_lv"] = pet["talent_lv"] or 1
    pet["skill_info"] = {int(k): {"id": int(s["id"]), "lv": int(s["lv"]), "lock": int(s.get("lock") or 0)}
                         for k, s in dict(pet.get("skill_info") or {}).items()}
    quals = dict(pet.get("qualifications") or {})
    pet["qualifications"] = {a: {"cur": int((quals.get(a) or {}).get("cur") or 0),
                                 "add": int((quals.get(a) or {}).get("add") or 0)} for a in ATTRS}
    for key in ("transfer_times", "be_transfer_times"):
        if key in pet:
            pet[key] = int(pet[key])
    return pet


def load(world: World, uid: int, create: bool = True) -> dict[str, Any] | None:
    """``MyPet``: the row with the cooldown and the day's gold rapid trainings brought up to date. Made on first use
    once the pet room is open (``adjustTrainTime``); without it, None."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid), ("status", "!=", 0)])
    if row is None:
        if not create or not switch.is_open(world, uid, SWITCH_PET):
            return None
        room = _room(world)
        row = {"uid": uid, "cd_time": 0, "cd_status": RAPID_FREE, "pet_slots": int(room["init_slot_num"]),
               "train_slots": int(room["init_train_slot"]), "warehouse_slots": int(room["init_warehouse_slot"]),
               "rapid_times": 0, "rapid_date": 0, "cur_pet": 0, "va_pet_info": {}}
        world.database.insert(TABLE, {**row, "status": 1})
    row = dict(row)
    for key in FIELDS:
        if key not in ("cd_status", "va_pet_info"):
            row[key] = int(row[key] or 0)
    row["warehouse_slots"] = row["warehouse_slots"] or int(_room(world)["init_warehouse_slot"])
    row["va_pet_info"] = {int(k): _fix_pet(dict(p)) for k, p in dict(row["va_pet_info"] or {}).items()}
    now = int(time.time())
    if row["cd_time"] <= now:
        row["cd_status"], row["cd_time"] = RAPID_FREE, now
    if not is_same_day(row["rapid_date"], REFRESH_TIME):
        row["rapid_date"], row["rapid_times"] = now, 0
    return row


def save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: row[k] for k in FIELDS[1:]}, [("uid", "=", row["uid"])])


def _cabin_level(world: World, uid: int) -> int:
    return sailboat.cabin_level(world, uid, sailboat.PET_ROOM)


def _reset_exp_lv(world: World, pet: dict[str, Any], exp: int, start: int, user_level: int) -> None:
    """``MyPet::resetExpLv``: turn experience into levels, up to the character's level (past it, the rest is
    lost); every ``kown_point_per_lv`` levels give a comprehension point."""
    table = world.table("EXP_TBL")[int(_cfg(world, pet["tid"])["lv_up_exp_id"])]
    per_level = int(_room(world)["kown_point_per_lv"])
    level = pet["lv"] + 1
    need = int(table.get(level) or 0)
    while exp >= need:
        if level > user_level:
            exp = 0
            break
        if level % per_level == 0:
            pet["know_points"] += 1
        pet["lv"] = level
        exp -= need
        level += 1
        need = int(table.get(level) or 0)
    pet["exp"] = exp
    pet["train_start_time"] = start


def adjust_train(world: World, uid: int, row: dict[str, Any]) -> None:
    """``PetLogic::adjustTrainTime``: training experience up to now (whole minutes; the seconds carry over)."""
    cabin = _cabin_level(world, uid) or 1
    coefficient = int(_room(world)["exp_coefficient"])
    user_level = user.master_level(world, uid)
    now = int(time.time())
    for pet in row["va_pet_info"].values():
        start = pet["train_start_time"]
        if start:
            if pet["lv"] < user_level:
                minutes, seconds = divmod(now - start, 60)
                _reset_exp_lv(world, pet, minutes * cabin * coefficient + pet["exp"], now - seconds, user_level)
            else:
                pet["train_start_time"] = now
        else:
            _reset_exp_lv(world, pet, pet["exp"], 0, user_level)


def _session_row(session: Session) -> dict[str, Any]:
    """The pets with training brought up to date (``PetLogic::getUserPetInfo``)."""
    world, uid = session.world, _uid(session)
    row = load(world, uid)
    if row is None:
        raise RpcError("fake", "the pet room is not open")
    adjust_train(world, uid, row)
    return row


def _pet(row: dict[str, Any], pet_id: Any, out_of_warehouse: bool = True) -> dict[str, Any]:
    """``checkPetExist`` (and ``inWareHouse``)."""
    pet = row["va_pet_info"].get(int(pet_id))
    if pet is None or out_of_warehouse and pet["in_warehouse"] == IN_WAREHOUSE:
        raise RpcError("fake", f"no pet {pet_id} at hand")
    result: dict[str, Any] = pet
    return result


def _new_slots(skills: dict[int, dict[str, int]], num: int) -> None:
    """``generateSkillSlot``: empty skill slots under random ids."""
    for _ in range(max(num, 0)):
        slot = random.randint(10000, 99999)
        while slot in skills:
            slot = random.randint(10000, 99999)
        skills[slot] = {"id": slot, "lv": 0, "lock": UNLOCK}


def _clear_pet(world: World, row: dict[str, Any], pet_id: int, tid: int) -> dict[str, Any]:
    """``MyPet::clearPetInfo``: a level 1 pet with its starting skills; growth and aptitudes are kept."""
    cfg = _cfg(world, tid)
    ids = list(dict(cfg["init_skill_ids"] or {}).values())
    levels = list(dict(cfg["init_skill_lvs"] or {}).values())
    skills: dict[int, dict[str, int]] = {}
    for index, skill in enumerate(ids):
        if int(skill):
            skills[int(skill)] = {"id": int(skill), "lv": int(levels[index]), "lock": UNLOCK}
    slots = int(cfg["init_skill_num"]) - (0 if not ids or not int(ids[0]) else len(ids))
    _new_slots(skills, slots)
    old = row["va_pet_info"].get(pet_id) or {}
    pet = {"id": pet_id, "tid": tid, "lv": 1, "exp": 0, "train_start_time": 0,
           "know_points": int(cfg["understand_init"]), "skill_info": skills, "in_warehouse": OUT_WAREHOUSE,
           "grow_up_exp": int(old.get("grow_up_exp") or 0), "grow_up_lv": int(old.get("grow_up_lv") or 0),
           "qualifications": old.get("qualifications") or {a: {"cur": 0, "add": 0} for a in ATTRS},
           "talent_lv": 1, "talent_lose_times": 0}
    row["va_pet_info"][pet_id] = pet
    return pet


def _count(row: dict[str, Any], where: int) -> int:
    return sum(1 for p in row["va_pet_info"].values() if p["in_warehouse"] == where)


def hatch(world: World, uid: int, tid: int) -> dict[str, Any] | None:
    """``EnPet::hatch``: a new pet from an egg; None when every pet slot is taken."""
    if _cabin_level(world, uid) <= 0 or not switch.is_open(world, uid, SWITCH_PET):
        raise RpcError("fake", "the pet room is not open")
    row = load(world, uid)
    assert row is not None
    if row["pet_slots"] <= _count(row, OUT_WAREHOUSE):
        return None
    pet_id = max(row["va_pet_info"], default=0) + 1
    pet = _clear_pet(world, row, pet_id, tid)
    save(world, row)
    from . import achievements

    achievements.notify(world, uid, achievements.OWN_PET, tid)
    achievements.notify(world, uid, achievements.PET_TYPE_NUM, 1)
    return pet


def open_train_slot(world: World, uid: int, cabin_level: int) -> None:
    """``EnPet::openTrainSlot``: the pet cabin's upgrade opens a training slot at ``next_slot_lvs``."""
    row = load(world, uid)
    if row is None:
        return
    need = dict(_room(world)["next_slot_lvs"] or {}).get(row["train_slots"])
    if need is not None and int(need) <= cabin_level:
        row["train_slots"] += 1
        save(world, row)


def _top(world: World, pet: dict[str, Any], attr: str) -> float:
    """``__getPetQualificationTop``"""
    cfg = _cfg(world, pet["tid"])
    return float((int(cfg["qualifications_base"]) + int(cfg["qualifications_up"]) * pet["grow_up_lv"])
            * int(cfg[f"{attr}_attr"]) / PERCENT)


def _skill_attrs(world: World, pet: dict[str, Any]) -> dict[int, float]:
    """``MyPet::calculateAllAttr``: the innate skill and the learnt skills."""
    cfg = _cfg(world, pet["tid"])
    skills = world.table("PET_SKILL")
    result: dict[int, float] = {}
    innate, innate_level = int(cfg.get("innate_skill_id") or 0), int(cfg.get("innate_skill_lv") or 0)
    if innate:
        data = skills[innate]
        for index, attr in dict(data["attrID"]).items():
            result[int(attr)] = innate_level * float(data["attrLv"][index])
    for skill in pet["skill_info"].values():
        data = skills.get(skill["id"])
        if not data:
            continue
        for index, attr in dict(data["attrID"]).items():
            result[int(attr)] = result.get(int(attr), 0) + skill["lv"] * float(data["attrLv"][index])
    return result


def _evolve(world: World, pet: dict[str, Any]) -> bool:
    """``MyPet::evolution``: with the growth experience and level, the pet becomes its next form."""
    tid = pet["tid"]
    evolution = world.table("PET_EVOLUTION").get(int(_cfg(world, tid)["evolution_id"] or 0))
    if not evolution or not int(evolution["after_evolution_id"] or 0):
        return False
    if int(evolution["grow_up_need_exp"]) > pet["grow_up_exp"] or int(evolution["grow_up_need_lv"]) > pet["lv"]:
        return False
    new_tid = int(evolution["after_evolution_id"])
    old_skills = list(dict(_cfg(world, tid)["can_acquire_skills"] or {}).values())
    new_skills = list(dict(_cfg(world, new_tid)["can_acquire_skills"] or {}).values())
    for skill_id in list(pet["skill_info"]):  # changeSkillToHighLv
        for index, old in enumerate(old_skills):
            target = int(new_skills[index]) if index < len(new_skills) else 0
            if int(old) == skill_id and target and target != skill_id and skill_id in pet["skill_info"]:
                pet["skill_info"][target] = {**pet["skill_info"].pop(skill_id), "id": target}
    pet["tid"] = new_tid
    pet["know_points"] += int(_cfg(world, new_tid)["understand_init"]) - int(_cfg(world, tid)["understand_init"])
    pet["grow_up_exp"] -= int(evolution["grow_up_need_exp"])
    pet["grow_up_lv"] += 1
    return True


def _all_exp(world: World, pet: dict[str, Any]) -> tuple[int, int]:
    """``__calculateAllExp``: (experience of the levels reached + current, all growth experience)."""
    cfg = _cfg(world, pet["tid"])
    table = world.table("EXP_TBL")[int(cfg["lv_up_exp_id"])]
    normal = pet["exp"] + sum(int(v) for k, v in table.items() if int(k) <= pet["lv"])
    evolution = world.table("PET_EVOLUTION").get(int(cfg["evolution_id"] or 0)) or {}
    return normal, pet["grow_up_exp"] + int(evolution.get("total_evolution_exp") or 0)


def _x1(x: float, up: int) -> float:
    """``__giveMeX1``"""
    if x <= up * 5:
        return x
    if x < up * 10:
        return x * 2 - up * 5
    if x < up * 15:
        return x * 3 - up * 15
    if x < up * 20:
        return x * 4 - up * 30
    return x * 5 - up * 50


def _transfer_qualifications(world: World, row: dict[str, Any], src: dict[str, Any], dst: dict[str, Any]) -> None:
    """``MyPet::transferQualifications``: the target's aptitudes grow towards the source's, never past them."""
    room = _room(world)
    percent = int(room["qua_transfer_persent_up"] if src.get("transfer_times", 0) > 1 else room["qua_transfer_persent"])
    up = int(_cfg(world, dst["tid"])["qualifications_up"])
    for attr in ATTRS:
        have, get = src["qualifications"][attr]["cur"], dst["qualifications"][attr]["cur"]
        if have < get:
            continue
        y2 = _x1(have, up) * percent / PERCENT + _x1(get, up)
        if y2 < up * 5:
            y3 = y2
        elif y2 < up * 15:
            y3 = up * 5 + (y2 - up * 5) / 2
        elif y2 < up * 30:
            y3 = up * 10 + (y2 - up * 15) / 3
        elif y2 < up * 50:
            y3 = up * 15 + (y2 - up * 30) / 4
        else:
            y3 = up * 20 + (y2 - up * 50) / 5
        value = min(math.floor(y3), _top(world, dst, attr))
        dst["qualifications"][attr]["cur"] = int(min(value, have))


def _transfer_start(world: World, row: dict[str, Any], cur: Any, obj: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    if int(cur) == int(obj):
        raise RpcError("fake", "the same pet")
    src, dst = _pet(row, cur), _pet(row, obj)
    room = _room(world)
    if src.get("transfer_times", 0) > int(room["max_transfer_times"]) or \
            dst.get("be_transfer_times", 0) > int(room["max_be_transfer_times"]):
        raise RpcError("fake", "no transfers left")
    return src, dst


def _transfer_exp(world: World, uid: int, row: dict[str, Any], src: dict[str, Any], dst: dict[str, Any]) -> None:
    """``addTransferTimes`` + ``transferExp`` + ``adjustTrainTime``."""
    src["transfer_times"] = src.get("transfer_times", 0) + 1
    dst["be_transfer_times"] = dst.get("be_transfer_times", 0) + 1
    room = _room(world)
    (src_exp, src_grow), (_, dst_grow) = _all_exp(world, src), _all_exp(world, dst)
    dst["exp"] += math.floor(src_exp * int(room["exp_transfer_persent"]) / PERCENT)
    if src_grow > dst_grow:
        dst["grow_up_exp"] += min(math.floor(src_grow * int(room["gu_exp_transfer_persent"]) / PERCENT),
                                  src_grow - dst_grow)
    adjust_train(world, uid, row)


def _gold(world: World, uid: int, amount: int) -> bool:
    return amount <= 0 or user.add_resource(world, uid, "gold_num", -amount)


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("pet.getUserPetInfo")
def get_user_pet_info(session: Session) -> dict[str, Any]:
    row = _session_row(session)
    save(session.world, row)
    return row


@rpc("pet.getCDTime")
def get_cd_time(session: Session) -> int:
    row = _session_row(session)
    save(session.world, row)
    return max(int(row["cd_time"]) - int(time.time()), 0)


@rpc("pet.clearCDByGold")
def clear_cd_by_gold(session: Session) -> Any:
    world, row = session.world, _session_row(session)
    gold = math.ceil(max(row["cd_time"] - int(time.time()), 0) / int(_room(world)["gold_per_cd"]))
    if gold <= 0:
        return 0
    if not _gold(world, row["uid"], gold):
        return "err"
    row["cd_status"], row["cd_time"] = RAPID_FREE, int(time.time())
    save(world, row)
    return gold


@rpc("pet.openSlot")
def open_slot(session: Session) -> str:
    world, row = session.world, _session_row(session)
    vip = int(user.get_fields(world, row["uid"], ["vip"])["vip"])
    step = dict(world.table("VIP")[vip].get("pet_slots") or {}).get(row["pet_slots"] + 1)
    if not step or not _gold(world, row["uid"], int(step["gold"])):
        return "err"
    row["pet_slots"] += 1
    save(world, row)
    return "ok"


@rpc("pet.lockSkill")
def lock_skill(session: Session, pet_id: Any, skill_id: Any) -> str:
    world, row = session.world, _session_row(session)
    skills = _pet(row, pet_id, False)["skill_info"]
    skill = skills.get(int(skill_id))
    if skill is None:
        raise RpcError("fake", f"no skill {skill_id}")
    if skill["lock"] == LOCK:
        return "ok"
    locked = sum(1 for s in skills.values() if s["lock"] == LOCK)
    vip = int(user.get_fields(world, row["uid"], ["vip"])["vip"])
    step = dict(world.table("VIP")[vip].get("pet_skill_lock") or {}).get(locked + 1)
    if not step or not _gold(world, row["uid"], int(step["gold"])):
        return "err"
    skill["lock"] = LOCK
    save(world, row)
    return "ok"


@rpc("pet.unLockSkill")
def unlock_skill(session: Session, pet_id: Any, skill_id: Any) -> str:
    row = _session_row(session)
    skill = _pet(row, pet_id, False)["skill_info"].get(int(skill_id))
    if skill is None:
        raise RpcError("fake", f"no skill {skill_id}")
    skill["lock"] = UNLOCK
    save(session.world, row)
    return "ok"


@rpc("pet.equip")
def equip(session: Session, pet_id: Any) -> str:
    row = _session_row(session)
    row["cur_pet"] = _pet(row, pet_id)["id"]
    save(session.world, row)
    from . import city

    city.change_pet(session)  # RPCContext::addPet
    return "ok"


@rpc("pet.unequip")
def unequip(session: Session) -> str:
    row = _session_row(session)
    row["cur_pet"] = 0
    save(session.world, row)
    from . import city

    city.change_pet(session)  # RPCContext::delPet
    return "ok"


@rpc("pet.sell")
def sell(session: Session, pet_id: Any) -> str:
    world, row = session.world, _session_row(session)
    pet = _pet(row, pet_id, False)
    if row["cur_pet"] == pet["id"]:
        row["cur_pet"] = 0
    if not user.add_resource(world, row["uid"], "belly_num", int(_cfg(world, pet["tid"])["sell_belly"])):
        raise RpcError("fake", "belly")
    del row["va_pet_info"][pet["id"]]
    save(world, row)
    return "ok"


@rpc("pet.reborn")
def reborn(session: Session, pet_id: Any) -> Any:
    """Back to level 1 with the starting skills and points (growth and aptitudes kept), from ``reborn_lv``."""
    world, row = session.world, _session_row(session)
    pet = _pet(row, pet_id)
    if pet["lv"] < int(_room(world)["reborn_lv"]):
        return "err"
    training = pet["train_start_time"]
    pet = _clear_pet(world, row, pet["id"], pet["tid"])
    start = int(time.time()) if training else 0
    pet["train_start_time"] = start
    save(world, row)
    return start


@rpc("pet.train")
def train(session: Session, pet_id: Any) -> int:
    """rpcfw counted the training pets but never compared them with ``train_slots``; neither does this."""
    world, row = session.world, _session_row(session)
    pet = _pet(row, pet_id)
    pet["train_start_time"] = int(time.time())
    save(world, row)
    task.notify_operate(world, row["uid"], OPERATE_PET_TRAIN)
    return int(pet["train_start_time"])


@rpc("pet.stopTrain")
def stop_train(session: Session, pet_id: Any) -> str:
    row = _session_row(session)
    _pet(row, pet_id)["train_start_time"] = 0
    save(session.world, row)
    return "ok"


@rpc("pet.understand")
def understand(session: Session, pet_id: Any) -> Any:
    """Spend a comprehension point. ``stat``: 0 a new slot, a skill id learnt or raised, -1 a skill at its top."""
    world, row = session.world, _session_row(session)
    pet = _pet(row, pet_id)
    stat = comprehend(world, pet)
    if isinstance(stat, str):
        return stat
    save(world, row)
    from . import achievements

    learnt = sum(1 for skill in pet["skill_info"].values() if skill["lv"] > 0)
    achievements.notify(world, _uid(session), achievements.PET_SKILL_TYPE_NUM, learnt)
    return {"petInfo": pet, "stat": stat}


def comprehend(world: World, pet: dict[str, Any]) -> int | str:
    """The comprehension itself (also co-pets'): the ``stat``, or ``err`` / ``full`` with nothing spent."""
    cfg = _cfg(world, pet["tid"])
    if pet["know_points"] <= 0:
        return "err"
    skills = pet["skill_info"]
    limit, top = int(cfg["skill_limit"]), int(cfg["limit_lv"])
    if len(skills) >= limit and all(s["lv"] >= top for s in skills.values()):
        return "full"
    plus, lv_up = dict(cfg["skill_num_plus_weight"] or {}), dict(cfg["skill_lv_up_weight"] or {})
    learnable = [int(s) for s in dict(cfg["can_acquire_skills"] or {}).values() if int(s) and int(s) not in skills]
    choices: dict[int, dict[str, Any]] = {}
    if len(skills) < limit:
        choices[len(choices)] = {"key": "open", "weight": int(plus.get(len(skills)) or 0)}
    empty_slot = 0
    for skill in skills.values():
        if skill["lv"] == 0:
            if learnable:  # 🧪 rpcfw looped forever looking for a skill not yet learnt
                choices[len(choices)] = {"key": "skill", "weight": int(lv_up.get(0) or 0)}
            empty_slot = skill["id"]
        else:
            choices[len(choices)] = {"key": "lv", "id": skill["id"], "weight": int(lv_up.get(skill["lv"]) or 0)}
    if not choices or not any(c["weight"] for c in choices.values()):
        return "full"
    picked = choices[item.weighted_sample(choices, 1, replace=False)[0]]
    stat = 0
    if picked["key"] == "open":
        _new_slots(skills, 1)
    elif picked["key"] == "skill":
        stat = random.choice(learnable)
        del skills[empty_slot]
        skills[stat] = {"id": stat, "lv": 1, "lock": UNLOCK}
    elif skills[picked["id"]]["lv"] < top:
        skills[picked["id"]]["lv"] += 1
        stat = picked["id"]
    else:
        stat = -1
    pet["know_points"] -= 1
    return stat


def _rapid_checks(world: World, row: dict[str, Any], pet_id: Any) -> tuple[dict[str, Any], int] | None:
    pet = _pet(row, pet_id)
    if not pet["train_start_time"]:
        raise RpcError("fake", "the pet is not training")
    cabin = _cabin_level(world, row["uid"])
    if cabin <= 0:
        raise RpcError("fake", "no pet cabin")
    if pet["lv"] >= user.master_level(world, row["uid"]):
        return None
    return pet, cabin


@rpc("pet.rapid")
@bag._failing_returns(lambda: "err")
def rapid(session: Session, pet_id: Any) -> str:
    world, row = session.world, _session_row(session)
    checked = _rapid_checks(world, row, pet_id)
    if checked is None or row["cd_status"] == RAPID_BUSY:
        return "err"
    pet, cabin = checked
    room = _room(world)
    costs = [int(v) * cabin for v in dict(room["rapid_res_base"]).values()]
    uid = row["uid"]
    for column, cost in zip(("belly_num", "experience_num", "gold_num"), costs, strict=False):
        if cost and not user.add_resource(world, uid, column, -cost):
            raise bag._Failed
    row["cd_time"] += int(room["rapid_time_up"])
    if row["cd_time"] >= int(time.time()) + RAPID_MAX_TIME:
        row["cd_status"] = RAPID_BUSY
    pet["exp"] += cabin * int(room["rapid_exp_base"])
    adjust_train(world, uid, row)
    save(world, row)
    return "ok"


@rpc("pet.rapidByGold")
def rapid_by_gold(session: Session, pet_id: Any) -> str:
    world, row = session.world, _session_row(session)
    checked = _rapid_checks(world, row, pet_id)
    if checked is None:
        return "err"
    pet, cabin = checked
    room = _room(world)
    uid = row["uid"]
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    gold = (row["rapid_times"] * int(room["rapid_gold_up"]) + int(room["rapid_gold_base"])) * RAPID_GOLD_RATIO
    if not world.table("VIP")[vip].get("pet_rapid_open_lv") or not _gold(world, uid, gold):
        return "err"
    pet["exp"] += cabin * int(room["rapid_exp_base"]) * RAPID_GOLD_RATIO
    row["rapid_times"] += 1
    row["rapid_date"] = int(time.time())
    adjust_train(world, uid, row)
    save(world, row)
    return "ok"


@rpc("pet.getAllAttr")
def get_all_attr(session: Session, pet_id: Any) -> dict[int, float]:
    row = _session_row(session)
    return _skill_attrs(session.world, _pet(row, pet_id))


@rpc("pet.getAttr")
def get_attr(session: Session, pet_id: Any, attr_id: Any) -> float:
    return float(get_all_attr(session, pet_id).get(int(attr_id), 0))


def reset_skills(world: World, pet: dict[str, Any], points: int) -> None:
    """``MyPet::resetSkill`` (also co-pets'): unlocked skills back to the starting ones, the points back minus those
    in locked skills."""
    cfg = _cfg(world, pet["tid"])
    initial = {int(k): int(v) for k, v in dict(cfg.get("init_skill") or {}).items() if int(k)}
    locked = 0
    for key, skill in list(pet["skill_info"].items()):
        if skill["lock"] == LOCK:
            locked += skill["lv"] - initial.get(skill["id"], 0)
        elif skill["id"] in initial:
            skill["lv"] = initial[skill["id"]]
        else:
            del pet["skill_info"][key]
    _new_slots(pet["skill_info"], int(cfg["init_skill_num"]) - len(pet["skill_info"]))
    pet["know_points"] = points - locked


def _reset(session: Session, pet_id: Any, by_egg: bool) -> Any:
    """``PetLogic::reset``: the comprehension points back (minus those in locked skills); unlocked skills go back to
    the starting ones. Costs the pet's egg, or ``(points from levels + 1)`` gold."""
    world, row = session.world, _session_row(session)
    pet = _pet(row, pet_id)
    cfg = _cfg(world, pet["tid"])
    from_levels = pet["lv"] // int(_room(world)["kown_point_per_lv"]) * int(cfg["understand_grow"])
    points = from_levels + int(cfg["understand_init"])
    the_bag = bag.Bag(world, row["uid"])
    if by_egg:
        if not the_bag.delete_by_template(int(cfg["reset_t_id"]), 1):
            return "err"
    elif not _gold(world, row["uid"], (from_levels + RESET_GOLD_INIT) * RESET_GOLD_PER):
        return "err"
    reset_skills(world, pet, points)
    save(world, row)
    return {"points": pet["know_points"], "bag": the_bag.update() if by_egg else [], "pet": pet}


@rpc("pet.resetByEgg")
def reset_by_egg(session: Session, pet_id: Any) -> Any:
    return _reset(session, pet_id, True)


@rpc("pet.resetByGold")
def reset_by_gold(session: Session, pet_id: Any) -> Any:
    return _reset(session, pet_id, False)


@rpc("pet.openWarehouseSlot")
def open_warehouse_slot(session: Session) -> str:
    world, row = session.world, _session_row(session)
    room = _room(world)
    gold = int(room["warehouse_slot_gold_base"]) + int(room["warehouse_slot_gold_up"]) * (
        row["warehouse_slots"] - int(room["init_warehouse_slot"]))
    vip = int(user.get_fields(world, row["uid"], ["vip"])["vip"])
    if int(world.table("VIP")[vip].get("max_warehouse_num") or 0) <= row["warehouse_slots"]:
        return "err"
    if not _gold(world, row["uid"], gold):
        return "err"
    row["warehouse_slots"] += 1
    save(world, row)
    return "ok"


@rpc("pet.putInWarehouse")
def put_in_warehouse(session: Session, pet_id: Any) -> str:
    row = _session_row(session)
    pet = _pet(row, pet_id, False)
    if pet["train_start_time"] or row["cur_pet"] == pet["id"] or row["warehouse_slots"] <= _count(row, IN_WAREHOUSE):
        raise RpcError("fake", "the pet cannot go to the warehouse")
    pet["in_warehouse"] = IN_WAREHOUSE
    save(session.world, row)
    return "ok"


@rpc("pet.getOutWarehouse")
def get_out_warehouse(session: Session, pet_id: Any) -> str:
    row = _session_row(session)
    pet = _pet(row, pet_id, False)
    if row["pet_slots"] <= _count(row, OUT_WAREHOUSE):
        raise RpcError("fake", "no free pet slot")
    pet["in_warehouse"] = OUT_WAREHOUSE
    save(session.world, row)
    return "ok"


@rpc("pet.commitRefresh")
def commit_refresh(session: Session, pet_id: Any) -> str:
    row = _session_row(session)
    for qual in _pet(row, pet_id)["qualifications"].values():
        qual["cur"] = max(qual["cur"] + qual["add"], 0)
        qual["add"] = 0
    save(session.world, row)
    return "ok"


@rpc("pet.rollbackRefresh")
def rollback_refresh(session: Session, pet_id: Any) -> str:
    row = _session_row(session)
    for qual in _pet(row, pet_id)["qualifications"].values():
        qual["add"] = 0
    save(session.world, row)
    return "ok"


@rpc("pet.feedingAll")
def feeding_all(session: Session, pet_id: Any) -> dict[str, Any]:
    """Every fish in the bag (except the aptitude fish) becomes growth experience."""
    world, row = session.world, _session_row(session)
    pet = _pet(row, pet_id)
    the_bag = bag.Bag(world, row["uid"])
    fish = world.table("FISH")
    counts: dict[int, int] = {}
    for item_id in the_bag.item_ids_by_type(item.FISH):
        got = item.get(world, item_id)
        if got is not None:
            tid = int(got["item_template_id"])
            counts[tid] = counts.get(tid, 0) + int(got["item_num"])
    for tid, num in counts.items():
        if tid not in fish or int(fish[tid]["is_qualifications"]) == 1:
            continue
        if the_bag.delete_by_template(tid, num):
            pet["grow_up_exp"] += int(fish[tid]["feed_base"]) * num
    save(world, row)
    return {"bagInfo": the_bag.update(), "exp": pet["grow_up_exp"]}


@rpc("pet.feedingOnce")
def feeding_once(session: Session, pet_id: Any, item_tid: Any) -> Any:
    world, row = session.world, _session_row(session)
    pet = _pet(row, pet_id)
    fish = world.table("FISH").get(int(item_tid))
    the_bag = bag.Bag(world, row["uid"])
    if fish is None or not the_bag.delete_by_template(int(item_tid), 1):
        return "err"
    pet["grow_up_exp"] += int(fish["feed_base"])
    save(world, row)
    return the_bag.update()


@rpc("pet.refreshQualifications")
def refresh_qualifications(session: Session, pet_id: Any, item_tid: Any) -> Any:
    """Use aptitude fish (``need_fishes``: more as the aptitudes grow) to roll changes to some aptitudes; kept by
    ``commitRefresh``."""
    world, row = session.world, _session_row(session)
    pet = _pet(row, pet_id)
    cfg = _cfg(world, pet["tid"])
    total = sum(q["cur"] for q in pet["qualifications"].values())
    need = next((int(n) for n, top in sorted((int(k), int(v)) for k, v in dict(cfg["need_fishes"]).items())
                 if total <= top), 0)
    fish = world.table("FISH").get(int(item_tid))
    if not need or fish is None:
        raise RpcError("fake", "no aptitude refresh")
    the_bag = bag.Bag(world, row["uid"])
    if not the_bag.delete_by_template(int(item_tid), need):
        return "err"
    open_attrs = [a for a in ATTRS if pet["qualifications"][a]["cur"] < _top(world, pet, a)]
    count = int(fish["rand_qualification_num"])
    if count == 0:
        chosen = [a for a in open_attrs if int(fish[f"qualification_{a}"]) == 1]
    else:
        chosen = random.sample(open_attrs, min(count, len(open_attrs)))
    up, fix = int(fish["qualification_up"]), int(fish["qualification_fix"])
    for attr in chosen:
        add, cur = random.randint(up - fix, up + fix), pet["qualifications"][attr]["cur"]
        top = _top(world, pet, attr)
        pet["qualifications"][attr]["add"] = int(top - cur) if cur + add > top else add
    save(world, row)
    return {"bagInfo": the_bag.update(), "qualifications": pet["qualifications"]}


@rpc("pet.evolution")
def evolution(session: Session, pet_id: Any) -> str:
    world, row = session.world, _session_row(session)
    if not _evolve(world, _pet(row, pet_id)):
        raise RpcError("fake", "the pet cannot evolve yet")
    save(world, row)
    return "ok"


@rpc("pet.transfer")
def transfer(session: Session, cur_pet: Any, obj_pet: Any, kind: Any) -> Any:
    """Pass half the experience and growth and part of the aptitudes to another pet (500 / 1000 gold, or 1 / 2 of
    item 120011)."""
    world, row = session.world, _session_row(session)
    uid = row["uid"]
    src, dst = _transfer_start(world, row, cur_pet, obj_pet)
    room = _room(world)
    again = src.get("transfer_times", 0) > 0
    the_bag = bag.Bag(world, uid)
    if int(kind) == TRANSFER_GOLD:
        if not _gold(world, uid, int(room["transfer_gold_up" if again else "transfer_gold"])):
            return "err"
    elif int(kind) == TRANSFER_ITEM:
        need = room["transfer_items_up" if again else "transfer_items"]
        if not the_bag.delete_by_template(int(need["id"]), int(need["num"])):
            return "err"
    else:
        raise RpcError("fake", f"no transfer type {kind}")
    _transfer_exp(world, uid, row, src, dst)
    while _evolve(world, dst):
        pass
    _transfer_qualifications(world, row, src, dst)
    save(world, row)
    return {"ret": "ok", "bag": the_bag.update() if int(kind) == TRANSFER_ITEM else [], "pet": dst}


@rpc("pet.advanceTransfer")
def advance_transfer(session: Session, cur_pet: Any, obj_pet: Any) -> Any:
    """Item 120038: like ``transfer`` without evolving, and the talent level passes too."""
    world, row = session.world, _session_row(session)
    uid = row["uid"]
    src, dst = _transfer_start(world, row, cur_pet, obj_pet)
    the_bag = bag.Bag(world, uid)
    if not the_bag.delete_by_template(ADVANCE_TRANSFER_ITEM, 1):
        return "err"
    _transfer_exp(world, uid, row, src, dst)
    _transfer_qualifications(world, row, src, dst)
    dst["talent_lv"] = src["talent_lv"]
    save(world, row)
    return {"ret": "ok", "bag": the_bag.update(), "petsource": src, "pettarget": dst}


@rpc("pet.degenerateToEgg")
@bag._failing_returns(lambda: "err")
def degenerate_to_egg(session: Session, pet_id: Any) -> Any:
    """Back into its egg for 10 gold, below growth level 5."""
    world, row = session.world, _session_row(session)
    pet = _pet(row, pet_id, False)
    if pet["grow_up_lv"] >= DEGENERATE_MAX_GROWTH or not _gold(world, row["uid"], DEGENERATE_GOLD):
        return "err"
    if row["cur_pet"] == pet["id"]:
        row["cur_pet"] = 0
    del row["va_pet_info"][pet["id"]]
    the_bag = bag.Bag(world, row["uid"])
    if not the_bag.add_by_template(int(_cfg(world, pet["tid"])["reset_t_id"]), 1):
        raise bag._Failed
    save(world, row)
    return the_bag.update()


@rpc("pet.addPetSkill")
def add_pet_skill(session: Session, pet_id: Any, item_template_id: Any, num: Any) -> Any:
    """Items into comprehension points, one each (🧪 rpcfw added the points whether or not the items were there)."""
    world, row = session.world, _session_row(session)
    pet = _pet(row, pet_id)
    num = int(num)
    the_bag = bag.Bag(world, row["uid"])
    if num <= 0 or not the_bag.delete_by_template(int(item_template_id), num):
        raise RpcError("fake", "not enough items")
    pet["know_points"] += num
    save(world, row)
    return {"baginfo": the_bag.update(), "petInfo": {"id": pet["id"], "know_points": pet["know_points"]}}


@rpc("pet.upTalentSkill")
def up_talent_skill(session: Session, pet_id: Any) -> dict[str, Any]:
    """``PET_SKILL_UP``: the next talent level for its item, with ``success`` (+ ``fail`` per failure so far) / 100 %
    chance."""
    world, row = session.world, _session_row(session)
    pet = _pet(row, pet_id)
    step = (world.table("PET_SKILL_UP").get(pet["tid"]) or {}).get(pet["talent_lv"] + 1)
    if not step:
        raise RpcError("fake", "no next talent level")
    the_bag = bag.Bag(world, row["uid"])
    if not the_bag.delete_many_by_template({int(k): int(v) for k, v in dict(step["item_need"]).items()}):
        raise RpcError("fake", "not enough items")
    rate = min(math.floor(int(step["success"]) + int(step["fail"]) * pet["talent_lose_times"]) / 100, 100)
    result: dict[str, Any] = {}
    if rate >= random.randint(0, 100):
        pet["talent_lose_times"] = 0
        pet["talent_lv"] += 1
        result["ret"] = "ok"
    else:
        pet["talent_lose_times"] += 1
        result["ret"] = "err"
    save(world, row)
    result["bag"] = the_bag.update()
    return result


@rpc("pet.getUserPetCollectionInfo")
def get_user_pet_collection_info(session: Session) -> None:
    """Empty in rpcfw."""
    return None


@rpc("pet.getPrize")
def get_prize(session: Session, prize_id: Any) -> None:
    """Empty in rpcfw."""
    return None
