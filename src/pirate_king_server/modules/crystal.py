"""Ancient crystals ("Luyện tinh thạch", ``rpcfw/module/crystal``, ``t_crystal``); switch 48.

Summon a crystal (one of 9, weighted), raise it to level 5 with experience or gold (each step may fail and end the
raising), or straight to 5 for 300 gold, then collect: ``CRYSTAL_REWARD`` × 4^(level-1) (twice that after a failed
gold step). 5 summons a day, saved up to 15.

🧪 Changed from rpcfw, which checked nothing: a summon needs one left; raising and collecting need a crystal, and
raising stops at level 5 or after a failure; experience and gold must be there. rpcfw added the day's summons on every
read once a day had passed (so reading again refilled them); here the refill moves ``summon_time`` on."""

from __future__ import annotations

import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import days_between
from ..world import World
from . import astrolabe, bag, jewelry, soul, switch, task, user

TABLE = "t_crystal"
FIELDS = ["uid", "crystal_id", "crystal_lv", "crystal_satus", "last_crystal_times", "summon_time"]
SWITCH_CRYSTAL = 48
OPERATE_CRYSTAL_SUMMON = 50
SUMMONS_A_DAY, SUMMONS_MAX = 5, 15
MAX_LEVEL, TO_MAX_GOLD = 5, 300
REWARD_ITEM = 120015
#: crystal_satus
NONE, FULL, GOLD_FAILED, EXP_FAILED = 0, 1, 2, 3
#: rpcfw's weights (``Util::noBackSample`` of one)
CRYSTALS = {101: 5000, 102: 2500, 103: 1250, 104: 3000, 105: 1500, 106: 750, 107: 2000, 108: 1000, 109: 500}
EXP_STEP = {2: 9000, 3: 7000, 4: 4500, 5: 2500}
GOLD_STEP = {2: 10000, 3: 9000, 4: 6000, 5: 4000}


def _sample(weights: dict[int, int]) -> int:
    return random.choices(list(weights), list(weights.values()))[0]


def _uid(session: Session) -> int:
    if session.uid is None or not switch.is_open(session.world, session.uid, SWITCH_CRYSTAL):
        raise RpcError("fake", "crystals are not open")
    return session.uid


def _save(world: World, info: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: v for k, v in info.items() if k != "uid"}, [("uid", "=", info["uid"])])


def load(world: World, uid: int) -> dict[str, Any]:
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        row = {"uid": uid, "crystal_id": 0, "crystal_lv": 0, "crystal_satus": 0,
               "last_crystal_times": SUMMONS_A_DAY, "summon_time": int(time.time())}
        world.database.insert(TABLE, row)
    info = {k: int(row[k]) for k in FIELDS}
    days = days_between(info["summon_time"])
    if days > 0:
        if info["last_crystal_times"] < SUMMONS_MAX:
            info["last_crystal_times"] = min(SUMMONS_MAX, info["last_crystal_times"] + SUMMONS_A_DAY * days)
        info["summon_time"] = int(time.time())
        _save(world, info)
    return info


@rpc("crystal.getInfo")
def get_info(session: Session) -> dict[str, Any]:
    return load(session.world, _uid(session))


@rpc("crystal.summon")
def summon(session: Session) -> int:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    if info["last_crystal_times"] <= 0:
        raise RpcError("fake", "no summons left")
    if info["crystal_id"]:
        raise RpcError("fake", "a crystal is waiting to be collected")
    info.update(crystal_id=_sample(CRYSTALS), crystal_lv=1, crystal_satus=NONE, summon_time=int(time.time()))
    info["last_crystal_times"] -= 1
    _save(world, info)
    task.notify_operate(world, uid, OPERATE_CRYSTAL_SUMMON)
    return int(info["crystal_id"])


@rpc("crystal.onClickLvUp")
def on_click_lv_up(session: Session, kind: Any) -> None:
    """rpcfw: does nothing (and answers nothing)."""
    _uid(session)


@rpc("crystal.lvUp")
def lv_up(session: Session, kind: Any) -> dict[str, str]:
    """One step with experience (0) or gold (1); a failure ends the raising."""
    world, uid, kind = session.world, _uid(session), int(kind)
    info = load(world, uid)
    if not info["crystal_id"] or info["crystal_satus"] != NONE or info["crystal_lv"] >= MAX_LEVEL:
        raise RpcError("fake", "nothing to raise")
    config = world.table("CRYSTAL")
    if kind == 0:
        column, cost = "experience_num", int(config["experienceRank"][info["crystal_lv"]]["experience"])
        steps, failed = EXP_STEP, EXP_FAILED
    elif kind == 1:
        column, cost = "gold_num", int(config["goldRank"][info["crystal_lv"]]["gold"])
        steps, failed = GOLD_STEP, GOLD_FAILED
    else:
        raise RpcError("fake", f"unknown kind {kind}")
    if not user.add_resource(world, uid, column, -cost):
        raise RpcError("fake", "not enough to pay")
    if info["crystal_lv"] > _sample(steps):
        info["crystal_satus"] = failed
        _save(world, info)
        return {"result": "err"}
    info["crystal_lv"] += 1
    if info["crystal_lv"] == MAX_LEVEL:
        info["crystal_satus"] = FULL
    _save(world, info)
    return {"result": "ok"}


@rpc("crystal.lvUpByGold")
def lv_up_by_gold(session: Session) -> str:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    if not info["crystal_id"] or info["crystal_satus"] != NONE:
        raise RpcError("fake", "nothing to raise")
    if not user.add_resource(world, uid, "gold_num", -TO_MAX_GOLD):
        raise RpcError("fake", "not enough gold")
    info.update(crystal_lv=MAX_LEVEL, crystal_satus=FULL)
    _save(world, info)
    return "ok"


@rpc("crystal.getResource")
def get_resource(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    if not info["crystal_id"]:
        raise RpcError("fake", "no crystal")
    base = 4 ** (info["crystal_lv"] - 1) * (2 if info["crystal_satus"] == GOLD_FAILED else 1)
    the_bag = bag.Bag(world, uid)
    for key, val in world.table("CRYSTAL_REWARD")[info["crystal_id"]].items():
        val = int(val)
        if key == "belly":
            user.add_resource(world, uid, "belly_num", val * base)
        elif key == "experience":
            user.add_resource(world, uid, "experience_num", val * base)
        elif key == "item_num":
            if not the_bag.add_by_template(REWARD_ITEM, val * base):
                raise RpcError("fake", "the bag is full")
        elif key == "prestige":
            user.add_resource(world, uid, "prestige_num", val)
        elif key == "jewelryElement":
            jewelry.add_stones(world, uid, element=val * base)
        elif key == "jewelryEnery":
            jewelry.add_stones(world, uid, energy=val * base)
        elif key == "starstone":
            astrolabe.add_stone(world, uid, val * base)
        elif key == "blueSoul":
            row = soul.load(world, uid)
            row["blue"] += val * base
            soul.save(world, row)
    info.update(crystal_id=0, crystal_lv=0, crystal_satus=NONE)
    _save(world, info)
    return {"hero": [], "bag": the_bag.update()}
