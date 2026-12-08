"""Co-pets, the "mysterious second pet" (``rpcfw/module/copet``: ``CoPet``, ``CoPetLogic``, ``MyCoPet``, ``EnCoPet``;
client ``DeputyPetProxy``, switch 55).

A trimmed copy of the pet room (``pet.py``) in ``t_copet``: no training, warehouse, feeding or evolution. Co-pets
come from co-pet eggs (``petEggType`` 0) or from breeding two of your pets; they grow by swallowing other co-pets.

* Breeding (``born``): 50,000 belly; the parents' qualities summed pick ``PET_REPRODUCE[sum].output`` (weighted);
  12 hours of cooldown. Ten at once (``bornTwins``): 500,000 belly and gold for the cooldown (``ceil(cd / 864)``,
  +400 while the cooldown is full; otherwise for the breedings it skips, +100 per two).
* Swallowing gives the swallowed co-pet's experience plus its ``swallow_exp``; ``swallowAll`` swallows every
  unprotected co-pet of a lower quality.
* Comprehension, locks and skill reset (gold) work as for pets. An aptitude's cap grows with the co-pet's level
  (pets: with their growth level).
* Transfer: ``type`` 60 (10 gold) or 100 (1000 gold) per cent of the experience and aptitudes go to the other
  co-pet, which takes the experience from its own level; the giver falls back to level 1 with no aptitudes. The
  advanced transfer (2000 gold) moves everything and the talent level.
* Back to an egg (``changeToEgg``): free below level 10, else 10 gold.
* ``clearCDByGold``: a gold per 864 seconds. ``openSlot``: ``20 + (slots - 15) × 5`` gold.
* The equipped co-pet counts in battle (``battle/bonuses.pet``, already ported).

🧪 Checks the original lacked (it took the belly and gold without looking, bred during the cooldown and from pets
you do not have, swallowed missing or equipped co-pets, and gave points for items not there): breeding needs two
different pets of yours, the belly (and gold) and, for one co-pet, no full cooldown; a co-pet cannot swallow
itself, a protected or the equipped one; transfers take only types 60 / 100; ``addPetSkill`` and ``upTalentSkill``
need their items. Not ported: the co-pet following the character (``setFollow``, ``setShowCoPetID``: not in rpcfw),
the collection and its prizes (empty in rpcfw).
"""

from __future__ import annotations

import math
import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import bag, item, pet, sailboat, switch, user

TABLE = "t_copet"
FIELDS = ["uid", "cd_time", "cd_status", "pet_slots", "warehouse_slots", "cur_pet", "va_pet_info"]
#: ``SwitchDef::COPET``
SWITCH_COPET = 55
INIT_SLOTS = 12
BORN_BELLY, BORN_TEN_BELLY = 50000, 500000
BORN_CD = 43200
CD_SECONDS_PER_GOLD = 864
TRANSFER_GOLD = {60: 10, 100: 1000}
ADVANCE_TRANSFER_GOLD = 2000
EGG_FREE_BELOW_LEVEL, EGG_GOLD = 10, 10
PET_KEYS = ("id", "tid", "lv", "exp", "lock", "know_points", "skill_info", "qualifications", "talent_lv",
            "talent_lose_times", "transfer_times", "be_transfer_times")


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _fix(raw: dict[str, Any]) -> dict[str, Any]:
    fixed = pet._fix_pet(dict(raw))
    fixed["lock"] = int(raw.get("lock") or 0)
    return {k: fixed[k] for k in PET_KEYS if k in fixed}


def load(world: World, uid: int) -> dict[str, Any]:
    """``MyCoPet``: the row (made on first use, 12 slots) with the cooldown brought up to date."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid), ("status", "!=", 0)])
    if row is None:
        row = {"uid": uid, "cd_time": 0, "cd_status": pet.RAPID_FREE, "pet_slots": INIT_SLOTS, "cur_pet": 0,
               "va_pet_info": {}, "warehouse_slots": int(world.table("PET_ROOM")["init_warehouse_slot"])}
        world.database.insert(TABLE, {**row, "status": 1})
    row = dict(row)
    for key in ("cd_time", "pet_slots", "warehouse_slots", "cur_pet"):
        row[key] = int(row[key] or 0)
    row["warehouse_slots"] = row["warehouse_slots"] or int(world.table("PET_ROOM")["init_warehouse_slot"])
    row["va_pet_info"] = {int(k): _fix(dict(p)) for k, p in dict(row["va_pet_info"] or {}).items()}
    now = int(time.time())
    if row["cd_time"] <= now:
        row["cd_status"], row["cd_time"] = pet.RAPID_FREE, now
    return row


def save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: row[k] for k in FIELDS[1:]}, [("uid", "=", row["uid"])])


def _row(session: Session) -> dict[str, Any]:
    return load(session.world, _uid(session))


def _copet(row: dict[str, Any], pet_id: Any) -> dict[str, Any]:
    found = row["va_pet_info"].get(int(pet_id))
    if found is None:
        raise RpcError("fake", f"no co-pet {pet_id}")
    result: dict[str, Any] = found
    return result


def _new(world: World, row: dict[str, Any], tid: int) -> dict[str, Any]:
    """``addNewPet`` / ``clearPetInfo``"""
    pet_id = max(row["va_pet_info"], default=0) + 1
    created = pet._clear_pet(world, row, pet_id, tid)
    created["lock"] = 0
    row["va_pet_info"][pet_id] = new = {k: created[k] for k in PET_KEYS if k in created}
    return new


def _reset_exp(world: World, uid: int, target: dict[str, Any], exp: int) -> None:
    """``resetExpLv``"""
    pet._reset_exp_lv(world, target, exp, 0, user.master_level(world, uid))
    target.pop("train_start_time", None)


def _all_exp(world: World, target: dict[str, Any]) -> int:
    """``__calculateAllExp``: the experience of the levels reached plus the current."""
    table = world.table("EXP_TBL")[int(pet._cfg(world, target["tid"])["lv_up_exp_id"])]
    return int(target["exp"]) + sum(int(v) for k, v in table.items() if int(k) <= target["lv"])


def _top(world: World, target: dict[str, Any], attr: str) -> float:
    """``__getPetQualificationTop``: for co-pets the cap grows with the level."""
    cfg = pet._cfg(world, target["tid"])
    return float((int(cfg["qualifications_base"]) + int(cfg["qualifications_up"]) * target["lv"])
                 * int(cfg[f"{attr}_attr"]) / pet.PERCENT)


def _add_cd(row: dict[str, Any], seconds: int) -> None:
    """``addCDTime``: only while the cooldown is not full."""
    if row["cd_status"] == pet.RAPID_FREE:
        row["cd_time"] += seconds
        if row["cd_time"] >= int(time.time()) + pet.RAPID_MAX_TIME:
            row["cd_status"] = pet.RAPID_BUSY


def _cd_left(row: dict[str, Any]) -> int:
    return max(int(row["cd_time"]) - int(time.time()), 0)


def hatch(world: World, uid: int, tid: int) -> dict[str, Any] | None:
    """``EnCoPet::hatch``: a co-pet from its egg; None when every slot is taken."""
    if sailboat.cabin_level(world, uid, sailboat.PET_ROOM) <= 0 or not switch.is_open(world, uid, SWITCH_COPET):
        raise RpcError("fake", "the co-pet room is not open")
    row = load(world, uid)
    if row["pet_slots"] <= len(row["va_pet_info"]):
        return None
    new = _new(world, row, tid)
    save(world, row)
    return new


# -- RPC methods ------------------------------------------------------------------------------------------------------
@rpc("copet.getUserPetInfo")
def get_user_pet_info(session: Session) -> dict[str, Any]:
    row = _row(session)
    save(session.world, row)
    return row


def _breed(session: Session, left: Any, right: Any, count: int) -> dict[str, Any]:
    """``born`` / ``bornTwins``: offspring of two of the character's pets."""
    world, uid = session.world, _uid(session)
    row = load(world, uid)
    parents = pet.load(world, uid, create=False)
    if parents is None or int(left) == int(right):
        raise RpcError("fake", "two different pets are needed")
    quality = sum(int(pet._cfg(world, pet._pet(parents, p, False)["tid"])["quality"]) for p in (left, right))
    reproduce = world.table("PET_REPRODUCE").get(quality)
    if not reproduce:  # the original failed here as well (two low-quality parents)
        raise RpcError("fake", f"pets of qualities {quality} in all cannot breed")
    output = reproduce["output"]
    gold = 0
    if count > 1:
        left_cd = _cd_left(row)
        if row["cd_status"] == pet.RAPID_BUSY:
            gold = math.ceil(left_cd / CD_SECONDS_PER_GOLD) + 400
        else:
            skipped = math.ceil((72000 - left_cd) / BORN_CD)
            gold = math.ceil((skipped * BORN_CD + left_cd) / CD_SECONDS_PER_GOLD) + (9 - skipped) // 2 * 100
    elif row["cd_status"] == pet.RAPID_BUSY:
        raise RpcError("fake", "the breeding cooldown is full")
    fields = user.get_fields(world, uid, ["belly_num", "gold_num"])
    belly = BORN_TEN_BELLY if count > 1 else BORN_BELLY
    if int(fields["belly_num"]) < belly or int(fields["gold_num"]) < gold:
        raise RpcError("fake", "not enough belly or gold")
    user.add_resource(world, uid, "belly_num", -belly)
    if gold:
        user.add_resource(world, uid, "gold_num", -gold)
    pool = {int(pid): {"weight": int(weight)} for pid, weight in dict(output).items()}
    for _ in range(count):  # with replacement: the same kind can come more than once
        _new(world, row, int(item.weighted_sample(pool, 1, replace=True)[0]))
    _add_cd(row, BORN_CD)
    save(world, row)
    return row


@rpc("copet.born")
def born(session: Session, left: Any, right: Any, *_: Any) -> dict[str, Any]:
    return _breed(session, left, right, 1)


@rpc("copet.bornTwins")
def born_twins(session: Session, left: Any, right: Any, *_: Any) -> dict[str, Any]:
    return {"pet": _breed(session, left, right, 10)}


def _swallow_exp(world: World, eaten: dict[str, Any]) -> int:
    return _all_exp(world, eaten) + int(pet._cfg(world, eaten["tid"]).get("swallow_exp") or 0)


@rpc("copet.swallow")
def swallow(session: Session, pet_id: Any, eaten_id: Any) -> None:
    world, row = session.world, _row(session)
    eater, eaten = _copet(row, pet_id), _copet(row, eaten_id)
    if eater["id"] == eaten["id"] or eaten["lock"] or row["cur_pet"] == eaten["id"]:
        raise RpcError("fake", "this co-pet cannot be swallowed")
    exp = _swallow_exp(world, eaten)
    del row["va_pet_info"][eaten["id"]]
    _reset_exp(world, row["uid"], eater, eater["exp"] + exp)
    save(world, row)


@rpc("copet.swallowAll")
def swallow_all(session: Session, pet_id: Any) -> str:
    world, row = session.world, _row(session)
    eater = _copet(row, pet_id)
    quality = int(pet._cfg(world, eater["tid"])["quality"])
    exp = 0
    for other in list(row["va_pet_info"].values()):
        if other["lock"] == 0 and other["id"] != row["cur_pet"] and \
                quality > int(pet._cfg(world, other["tid"])["quality"]):
            exp += _swallow_exp(world, other)
            del row["va_pet_info"][other["id"]]
    _reset_exp(world, row["uid"], eater, eater["exp"] + exp)
    save(world, row)
    return "ok"


def _protect(session: Session, pet_id: Any, lock: int) -> None:
    row = _row(session)
    _copet(row, pet_id)["lock"] = lock
    save(session.world, row)


@rpc("copet.protect")
def protect(session: Session, pet_id: Any) -> None:
    _protect(session, pet_id, 1)


@rpc("copet.unProtect")
def unprotect(session: Session, pet_id: Any) -> None:
    _protect(session, pet_id, 0)


@rpc("copet.clearCDByGold")
def clear_cd_by_gold(session: Session) -> Any:
    world, row = session.world, _row(session)
    gold = math.ceil(_cd_left(row) / CD_SECONDS_PER_GOLD)
    if gold <= 0:
        return 0
    if not pet._gold(world, row["uid"], gold):
        return "err"
    row["cd_status"], row["cd_time"] = pet.RAPID_FREE, int(time.time())
    save(world, row)
    return gold


@rpc("copet.openSlot")
def open_slot(session: Session) -> str:
    world, row = session.world, _row(session)
    if not pet._gold(world, row["uid"], 20 + (row["pet_slots"] - 15) * 5):
        return "err"
    row["pet_slots"] += 1
    save(world, row)
    return "ok"


@rpc("copet.lockSkill")
def lock_skill(session: Session, pet_id: Any, skill_id: Any) -> str:
    world, row = session.world, _row(session)
    skills = _copet(row, pet_id)["skill_info"]
    skill = skills.get(int(skill_id))
    if skill is None:
        raise RpcError("fake", f"no skill {skill_id}")
    if skill["lock"] == pet.LOCK:
        return "ok"
    locked = sum(1 for s in skills.values() if s["lock"] == pet.LOCK)
    vip = int(user.get_fields(world, row["uid"], ["vip"])["vip"])
    step = dict(world.table("VIP")[vip].get("pet_skill_lock") or {}).get(locked + 1)
    if not step or not pet._gold(world, row["uid"], int(step["gold"])):
        return "err"
    skill["lock"] = pet.LOCK
    save(world, row)
    return "ok"


@rpc("copet.unLockSkill")
def unlock_skill(session: Session, pet_id: Any, skill_id: Any) -> str:
    row = _row(session)
    skill = _copet(row, pet_id)["skill_info"].get(int(skill_id))
    if skill is None:
        raise RpcError("fake", f"no skill {skill_id}")
    skill["lock"] = pet.UNLOCK
    save(session.world, row)
    return "ok"


@rpc("copet.equip")
def equip(session: Session, pet_id: Any) -> str:
    row = _row(session)
    row["cur_pet"] = _copet(row, pet_id)["id"]
    save(session.world, row)
    return "ok"


@rpc("copet.unequip")
def unequip(session: Session) -> str:
    row = _row(session)
    row["cur_pet"] = 0
    save(session.world, row)
    return "ok"


@rpc("copet.sell")
def sell(session: Session, pet_id: Any) -> str:
    world, row = session.world, _row(session)
    sold = _copet(row, pet_id)
    if row["cur_pet"] == sold["id"]:
        row["cur_pet"] = 0
    user.add_resource(world, row["uid"], "belly_num", int(pet._cfg(world, sold["tid"])["sell_belly"]))
    del row["va_pet_info"][sold["id"]]
    save(world, row)
    return "ok"


@rpc("copet.understand")
def understand(session: Session, pet_id: Any) -> Any:
    world, row = session.world, _row(session)
    target = _copet(row, pet_id)
    stat = pet.comprehend(world, target)
    if isinstance(stat, str):
        return stat
    save(world, row)
    return {"pet": target, "stat": stat}


@rpc("copet.getAllAttr")
def get_all_attr(session: Session, pet_id: Any) -> dict[int, float]:
    return pet._skill_attrs(session.world, _copet(_row(session), pet_id))


@rpc("copet.getAttr")
def get_attr(session: Session, pet_id: Any, attr_id: Any) -> float:
    return float(get_all_attr(session, pet_id).get(int(attr_id), 0))


@rpc("copet.reset")
def reset(session: Session, pet_id: Any) -> Any:
    """The comprehension points back for ``(points from levels + 1)`` gold."""
    world, row = session.world, _row(session)
    target = _copet(row, pet_id)
    cfg = pet._cfg(world, target["tid"])
    from_levels = target["lv"] // int(world.table("PET_ROOM")["kown_point_per_lv"]) * int(cfg["understand_grow"])
    if not pet._gold(world, row["uid"], (from_levels + pet.RESET_GOLD_INIT) * pet.RESET_GOLD_PER):
        return "err"
    pet.reset_skills(world, target, from_levels + int(cfg["understand_init"]))
    save(world, row)
    return target


@rpc("copet.commitRefresh")
def commit_refresh(session: Session, pet_id: Any) -> str:
    row = _row(session)
    for qual in _copet(row, pet_id)["qualifications"].values():
        qual["cur"] = max(qual["cur"] + qual["add"], 0)
        qual["add"] = 0
    save(session.world, row)
    return "ok"


@rpc("copet.rollbackRefresh")
def rollback_refresh(session: Session, pet_id: Any) -> str:
    row = _row(session)
    for qual in _copet(row, pet_id)["qualifications"].values():
        qual["add"] = 0
    save(session.world, row)
    return "ok"


@rpc("copet.refreshQualifications")
def refresh_qualifications(session: Session, pet_id: Any, item_tid: Any) -> Any:
    """Aptitude fish, as for pets (the cap by level)."""
    world, row = session.world, _row(session)
    target = _copet(row, pet_id)
    cfg = pet._cfg(world, target["tid"])
    total = sum(q["cur"] for q in target["qualifications"].values())
    need = next((int(n) for n, top in sorted((int(k), int(v)) for k, v in dict(cfg["need_fishes"]).items())
                 if total <= top), 0)
    fish = world.table("FISH").get(int(item_tid))
    if not need or fish is None:
        raise RpcError("fake", "no aptitude refresh")
    the_bag = bag.Bag(world, row["uid"])
    if not the_bag.delete_by_template(int(item_tid), need):
        return "err"
    open_attrs = [a for a in pet.ATTRS if target["qualifications"][a]["cur"] < _top(world, target, a)]
    count = int(fish["rand_qualification_num"])
    if count == 0:
        chosen = [a for a in open_attrs if int(fish[f"qualification_{a}"]) == 1]
    else:
        chosen = random.sample(open_attrs, min(count, len(open_attrs)))
    up, fix = int(fish["qualification_up"]), int(fish["qualification_fix"])
    for attr in chosen:
        add, cur = random.randint(up - fix, up + fix), target["qualifications"][attr]["cur"]
        top = _top(world, target, attr)
        target["qualifications"][attr]["add"] = int(top - cur) if cur + add > top else add
    save(world, row)
    return {"bagInfo": the_bag.update(), "qualifications": target["qualifications"]}


def _transfer(world: World, row: dict[str, Any], cur: Any, obj: Any, percent: int, gold: int) -> Any:
    """``transferExp`` + ``transferQualifications``"""
    if int(cur) == int(obj):
        raise RpcError("fake", "the same co-pet")
    src, dst = _copet(row, cur), _copet(row, obj)
    if not pet._gold(world, row["uid"], gold):
        return None
    _reset_exp(world, row["uid"], dst, math.floor(_all_exp(world, src) * percent / 100))
    src["lv"], src["exp"] = 1, 0
    for attr in pet.ATTRS:
        value = dst["qualifications"][attr]["cur"] + src["qualifications"][attr]["cur"] * percent / 100
        dst["qualifications"][attr]["cur"] = int(min(value, _top(world, dst, attr)))
        src["qualifications"][attr]["cur"] = 0
    return src, dst


@rpc("copet.transfer")
def transfer(session: Session, cur_pet: Any, obj_pet: Any, kind: Any) -> Any:
    world, row = session.world, _row(session)
    if int(kind) not in TRANSFER_GOLD:
        raise RpcError("fake", f"no transfer type {kind}")
    if _transfer(world, row, cur_pet, obj_pet, int(kind), TRANSFER_GOLD[int(kind)]) is None:
        return "err"
    save(world, row)
    return load(world, row["uid"])


@rpc("copet.advanceTransfer")
def advance_transfer(session: Session, cur_pet: Any, obj_pet: Any) -> Any:
    world, row = session.world, _row(session)
    moved = _transfer(world, row, cur_pet, obj_pet, 100, ADVANCE_TRANSFER_GOLD)
    if moved is None:
        return "err"
    src, dst = moved
    dst["talent_lv"] = src["talent_lv"]
    save(world, row)
    return load(world, row["uid"])


@rpc("copet.changeToEgg")
@bag._failing_returns(lambda: "err")
def change_to_egg(session: Session, pet_id: Any) -> Any:
    world, row = session.world, _row(session)
    target = _copet(row, pet_id)
    uid = row["uid"]
    if target["lv"] >= EGG_FREE_BELOW_LEVEL and not pet._gold(world, uid, EGG_GOLD):
        return "err"
    if row["cur_pet"] == target["id"]:
        row["cur_pet"] = 0
    del row["va_pet_info"][target["id"]]
    the_bag = bag.Bag(world, uid)
    if not the_bag.add_by_template(int(pet._cfg(world, target["tid"])["reset_t_id"]), 1):
        raise bag._Failed
    save(world, row)
    return {"gold": int(user.get_fields(world, uid, ["gold_num"])["gold_num"]), "bagInfo": the_bag.update()}


@rpc("copet.addPetSkill")
def add_pet_skill(session: Session, pet_id: Any, item_template_id: Any, num: Any) -> Any:
    world, row = session.world, _row(session)
    target = _copet(row, pet_id)
    num = int(num)
    the_bag = bag.Bag(world, row["uid"])
    if num <= 0 or not the_bag.delete_by_template(int(item_template_id), num):
        raise RpcError("fake", "not enough items")
    target["know_points"] += num
    save(world, row)
    return {"baginfo": the_bag.update(), "petInfo": {"id": target["id"], "know_points": target["know_points"]}}


@rpc("copet.upTalentSkill")
def up_talent_skill(session: Session, pet_id: Any) -> dict[str, Any]:
    world, row = session.world, _row(session)
    target = _copet(row, pet_id)
    step = (world.table("PET_SKILL_UP").get(target["tid"]) or {}).get(target["talent_lv"] + 1)
    if not step:
        raise RpcError("fake", "no next talent level")
    the_bag = bag.Bag(world, row["uid"])
    if not the_bag.delete_many_by_template({int(k): int(v) for k, v in dict(step["item_need"]).items()}):
        raise RpcError("fake", "not enough items")
    rate = min(math.floor(int(step["success"]) + int(step["fail"]) * target["talent_lose_times"]) / 100, 100)
    result: dict[str, Any] = {}
    if rate >= random.randint(0, 100):
        target["talent_lose_times"] = 0
        target["talent_lv"] += 1
        result["ret"] = "ok"
    else:
        target["talent_lose_times"] += 1
        result["ret"] = "err"
    save(world, row)
    result["bag"] = the_bag.update()
    return result


@rpc("copet.getUserPetCollectionInfo")
def get_user_pet_collection_info(session: Session) -> None:
    """Empty in rpcfw."""
    return None


@rpc("copet.getPrize")
def get_prize(session: Session, prize_id: Any) -> None:
    """Empty in rpcfw."""
    return None
