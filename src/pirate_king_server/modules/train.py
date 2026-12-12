"""The training room (``rpcfw/module/train``): crewmates (not the main character) gain experience over time.

* Training: a crewmate placed in a slot (2 at first, more for gold by VIP level) gains, per minute,
  ``train room level × exp_coefficient (80) × mode ratio`` experience, for the chosen time (1 hour to days; longer
  times and better modes cost gold or belly and need a VIP level). The experience is counted whenever the character
  next acts (rpcfw's ``AdjustTrainExp`` hook), at most 3 days at once.
* Rapid training ("đột phá"): an immediate ``train room level × 2400`` experience for ``30 × level`` experience
  points, adding 3 minutes to a cooldown that blocks once it reaches 4 hours (one gold per 10 minutes clears it).
  For gold: ten times the experience, no cooldown (VIP).

A crewmate cannot pass the main character's level by rapid training, and one in training cannot be dismissed.
🧪 rpcfw counted training past its end time when the character had been away (up to 3 days); it stops at the end
here.
"""

from __future__ import annotations

import math
import time
from typing import Any

from ..rpc import RpcError, Session, registry, rpc
from ..util import is_same_day
from ..world import World
from . import active, daytask, hero, sailboat, switch, task, user

TABLE = "t_train"
FIELDS = ["uid", "cd_time", "cd_status", "train_slots", "rapid_times", "rapid_date", "va_train_info"]
#: ``TrainConf``
MAX_TRAIN_TIME = 259200
RAPID_BUSY, RAPID_FREE = "B", "F"
LITTLE_WHITE_PERCENT = 10000
RAPID_GOLD_RATIO = 10
#: ``CopyConf::REFRESH_TIME``: the rapid-by-gold count resets at 4:00.
REFRESH_TIME = 14400
#: ``SwitchDef::TRAIN``; ``TaskOperateType::HERO_TRAIN`` / ``HERO_RAPID``
SWITCH_TRAIN = 9
OPERATE_HERO_TRAIN, OPERATE_HERO_RAPID = 8, 40
#: How often the experience of training is counted for a connected character (rpcfw: every request).
ADJUST_INTERVAL = 60
LAST_ADJUST = "train.last_adjust"
#: The server's experience rate of each mode (``TRAIN_ROOM.train_lv_ratio``), served to the client as
#: ``roomconfig.xml``'s ``expRate_pergrade`` (``net/xml_package.py``) so both count training alike. The client had
#: 50000 for mode 7 ("Kuja"); the server's data 2099999999. The client finds a training's mode from its rate.
EXP_RATES = (10000, 12000, 15000, 20000, 25000, 30000, 40000, 2099999999)


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _festival(world: World, column: str) -> float:
    from .copy import _festival_override

    return _festival_override(world, column)


def load(world: World, uid: int) -> dict[str, Any]:
    """``MyTrain``: the record, made once the training room is open (``fake`` before)."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        if not switch.is_open(world, uid, SWITCH_TRAIN):
            raise RpcError("fake", "the training room is not open")
        row = {"uid": uid, "cd_time": 0, "cd_status": RAPID_FREE,
               "train_slots": int(world.table("TRAIN_ROOM")["init_train_slot"]), "rapid_times": 0, "rapid_date": 0,
               "va_train_info": {}}
        world.database.insert(TABLE, {**row, "status": 1})
    row["va_train_info"] = {int(k): dict(v) for k, v in (row["va_train_info"] or {}).items()}
    now = int(time.time())
    if int(row["cd_time"]) <= now and row["cd_status"] != RAPID_FREE:
        row.update(cd_status=RAPID_FREE, cd_time=now)
    if not is_same_day(int(row["rapid_date"]), REFRESH_TIME, now):
        row.update(rapid_date=now, rapid_times=0)
    return row


def save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: row[k] for k in FIELDS if k != "uid"}, [("uid", "=", row["uid"])])


def is_training(world: World, uid: int, hid: int) -> bool:
    """``EnTrain::isTraining``"""
    row = world.database.select_one(TABLE, ["va_train_info"], [("uid", "=", uid)])
    return row is not None and hid in {int(k) for k in (row["va_train_info"] or {})}


def _room_level(world: World, uid: int) -> int:
    return sailboat.cabin_level(world, uid, sailboat.TRAIN_ROOM)


def adjust(world: World, uid: int, row: dict[str, Any]) -> dict[int, int]:
    """``TrainLogic::adjustTrainTime``: credit the whole minutes trained since last counted."""
    level = _room_level(world, uid) or 1
    coefficient = int(world.table("TRAIN_ROOM")["exp_coefficient"])
    now = int(time.time())
    master_level = user.master_level(world, uid)
    added: dict[int, int] = {}
    for hid, training in row["va_train_info"].items():
        start, end = int(training["train_start_time"]), int(training["train_end_time"])
        if start >= end:
            continue
        trained = min(now, end) - start
        minutes, seconds = divmod(min(trained, MAX_TRAIN_TIME), 60)
        if minutes == 0:
            continue
        exp = int(minutes * level * coefficient * float(training["train_mode"]) * _festival(world,
                                                                                            "festival_train_reward"))
        target = hero.get_row(world, hid)
        if target is not None:
            hero.add_exp(world, target, exp, master_level)
        training["train_start_time"] = min(now, end) - seconds
        added[hid] = exp
    if added:
        save(world, row)
    return added


def _info(world: World, uid: int) -> dict[str, Any]:
    row = load(world, uid)
    added = adjust(world, uid, row)
    return {**row, "addExp": added}


@registry.after_request
def _count_training(session: Session) -> None:
    """rpcfw's ``AdjustTrainExp`` hook: training experience is counted as the character plays."""
    if session.uid is None:
        return
    now = time.time()
    if now - session.values.get(LAST_ADJUST, 0) < ADJUST_INTERVAL:
        return
    session.values[LAST_ADJUST] = now
    world = session.world
    if world.database.select_one(TABLE, ["uid"], [("uid", "=", session.uid)]) is None:
        return
    adjust(world, session.uid, load(world, session.uid))


def _check_crewmate(world: World, uid: int, hid: int) -> dict[str, Any]:
    if hid <= 0:
        raise RpcError("fake", "no hero")
    row = hero.own_recruited(world, uid, hid)
    if hero.is_master_hero(int(row["htid"])):
        raise RpcError("fake", "the main character does not train")
    return row


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("train.getUserTrainInfo")
def get_user_train_info(session: Session) -> dict[str, Any]:
    return _info(session.world, _uid(session))


@rpc("train.openTrainSlot")
def open_train_slot(session: Session) -> str:
    world, uid = session.world, _uid(session)
    row = load(world, uid)
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    slot = (world.table("VIP")[vip].get("train_slots") or {}).get(int(row["train_slots"]) + 1)
    if not slot:
        return "err"
    if not user.add_resource(world, uid, "gold_num", -int(slot["gold"])):
        raise RpcError("fake", "not enough gold")
    row["train_slots"] = int(row["train_slots"]) + 1
    save(world, row)
    return "ok"


def _start(world: World, uid: int, row: dict[str, Any], hid: int, mode: int, duration: int) -> int:
    """``TrainLogic::startTrain`` (``mode`` and ``duration`` are 1-based)."""
    mode, duration = mode - 1, duration - 1
    room = world.table("TRAIN_ROOM")
    fields = user.get_fields(world, uid, ["vip", "gold_num", "belly_num"])
    vip = world.table("VIP")[int(fields["vip"])]
    if (not (vip.get("train_mode") or {}).get(mode) or not (vip.get("train_time") or {}).get(duration)
            or mode not in room["train_mode_golds"] or not room["train_time_golds"].get(duration)
            or not room["train_lv_ratio"].get(mode) or not room["train_time_sec"].get(duration)):
        raise RpcError("fake", "training mode or time not offered")
    gold = int(room["train_mode_golds"][mode]) + int(room["train_time_golds"][duration]["gold"])
    belly = int(room["train_time_golds"][duration]["belly"])
    if int(fields["belly_num"]) < belly or int(fields["gold_num"]) < gold:
        raise RpcError("fake", "not enough gold or belly")
    adjust(world, uid, row)
    now, seconds = int(time.time()), int(room["train_time_sec"][duration])
    row["va_train_info"][hid] = {"id": hid, "train_start_time": now,
                                 "train_mode": int(room["train_lv_ratio"][mode]) / LITTLE_WHITE_PERCENT,
                                 "train_last_time": seconds, "train_end_time": now + seconds}
    save(world, row)
    user.add_resource(world, uid, "gold_num", -gold)
    user.add_resource(world, uid, "belly_num", -belly)
    task.notify_operate(world, uid, OPERATE_HERO_TRAIN)
    return now + seconds


@rpc("train.startTrain")
def start_train(session: Session, hero_id: Any, mode: Any, duration: Any) -> int | str:
    world, uid, hid = session.world, _uid(session), int(hero_id)
    _check_crewmate(world, uid, hid)
    row = load(world, uid)
    if len(row["va_train_info"]) >= int(row["train_slots"]):
        return "err"
    return _start(world, uid, row, hid, int(mode), int(duration))


@rpc("train.changeTrainMode")
def change_train_mode(session: Session, hero_id: Any, mode: Any, duration: Any) -> int:
    world, uid, hid = session.world, _uid(session), int(hero_id)
    _check_crewmate(world, uid, hid)
    row = load(world, uid)
    if hid not in row["va_train_info"]:
        raise RpcError("fake", f"hero {hid} is not training")
    return _start(world, uid, row, hid, int(mode), int(duration))


@rpc("train.stopTrain")
def stop_train(session: Session, hero_id: Any) -> str:
    world, uid, hid = session.world, _uid(session), int(hero_id)
    _check_crewmate(world, uid, hid)
    row = load(world, uid)
    adjust(world, uid, row)
    row["va_train_info"].pop(hid, None)
    save(world, row)
    return "ok"


class AtCap(Exception):
    """The crewmate already has the main character's level: nothing to train."""

    def __init__(self, target: dict[str, Any]) -> None:
        super().__init__("the crewmate has reached the main character's level")
        self.target = target


def _at_cap(session: Session, target: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """🧪 The reply to a rapid training of a crewmate already at the cap: its real level, nothing spent. rpcfw
    refused it (``fake``), which the client ignores: the button seemed dead whenever the client's count of a
    training's experience was behind the server's. The client checks the cap itself before asking, so with the level
    in the reply it shows its own "reached the captain's level" tip from then on. It takes the reply as a success and
    lowers its shown gold / experience points by one rapid training's price, so the real amounts follow
    (``re.user.updateUser``)."""
    from . import city

    fields = user.get_fields(session.world, _uid(session), ["gold_num", "experience_num"])
    city._send(session, session, "re.user.updateUser",
               {"gold_num": int(fields["gold_num"]), "experience_num": int(fields["experience_num"])})
    return {**extra, "lv": int(target["level"]), "exp": int(target["exp"])}


def _rapid_check(world: World, uid: int, hid: int) -> tuple[dict[str, Any], dict[str, Any], int]:
    target = _check_crewmate(world, uid, hid)
    if int(target["level"]) >= user.master_level(world, uid):
        raise AtCap(target)
    row = load(world, uid)
    if hid not in row["va_train_info"]:
        raise RpcError("fake", f"hero {hid} is not training")
    level = _room_level(world, uid)
    if level <= 0:
        raise RpcError("fake", "no training room")
    return target, row, level


@rpc("train.rapid")
def rapid(session: Session, hero_id: Any) -> dict[str, Any]:
    result: dict[str, Any] = rapid_by_times(session, hero_id, 1)
    return result


@rpc("train.rapidByTimes")
def rapid_by_times(session: Session, hero_id: Any, times: Any) -> dict[str, Any]:
    """Rapid training, up to ``times`` in a row (stopping when the cost or the cooldown no longer allows)."""
    world, uid, hid, times = session.world, _uid(session), int(hero_id), int(times)
    if times <= 0:
        raise RpcError("fake", "no times")
    try:
        target, row, level = _rapid_check(world, uid, hid)
    except AtCap as cap:
        return _at_cap(session, cap.target, times=0)
    room = world.table("TRAIN_ROOM")
    costs = {"belly_num": 0, "experience_num": 1, "gold_num": 2}
    done = 0
    for _ in range(times):
        fields = user.get_fields(world, uid, list(costs))
        price = {col: int(room["rapid_res_base"].get(i, 0)) * level for col, i in costs.items()
                 if i in room["rapid_res_base"]}
        if any(int(fields[col]) < amount for col, amount in price.items()):
            break
        if row["cd_status"] == RAPID_BUSY:
            break
        now = int(time.time())
        row["cd_time"] = max(int(row["cd_time"]), now) + int(room["rapid_time_up"])
        if row["cd_time"] >= now + int(room["rapid_max_cd"]):
            row["cd_status"] = RAPID_BUSY
        exp = int(level * int(room["rapid_exp_base"]) * _festival(world, "festival_rapid_reward"))
        hero.add_exp(world, target, exp, user.master_level(world, uid))
        for col, amount in price.items():
            user.add_resource(world, uid, col, -amount)
        done += 1
        daytask.notify(world, uid, daytask.RAPID_HERO)
        task.notify_operate(world, uid, OPERATE_HERO_RAPID)
        active.add_times(world, uid, active.RAPID)
        from . import festival

        festival.add_ex_point(world, uid, festival.EX_RAPID)
    if done:
        save(world, row)
    adjust(world, uid, load(world, uid))
    target = hero.get_row(world, hid) or target
    return {"times": done, "lv": int(target["level"]), "exp": int(target["exp"])}


@rpc("train.rapidByGold")
def rapid_by_gold(session: Session, hero_id: Any) -> str | dict[str, Any]:
    """Rapid training for gold: ten times the experience, no cooldown; the price rises with the day's count."""
    world, uid, hid = session.world, _uid(session), int(hero_id)
    try:
        target, row, level = _rapid_check(world, uid, hid)
    except AtCap as cap:
        return _at_cap(session, cap.target)
    room = world.table("TRAIN_ROOM")
    gold = (int(row["rapid_times"]) * int(room["rapid_gold_up"]) + int(room["rapid_gold_base"])) * RAPID_GOLD_RATIO
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    if not world.table("VIP")[vip].get("rapid_open_lv"):
        return "err"
    if not user.add_resource(world, uid, "gold_num", -gold):
        return "err"
    exp = int(level * int(room["rapid_exp_base"]) * RAPID_GOLD_RATIO * _festival(world, "festival_rapid_reward"))
    hero.add_exp(world, target, exp, user.master_level(world, uid))
    row.update(rapid_date=int(time.time()), rapid_times=int(row["rapid_times"]) + 1)
    save(world, row)
    daytask.notify(world, uid, daytask.RAPID_HERO)
    task.notify_operate(world, uid, OPERATE_HERO_RAPID)
    active.add_times(world, uid, active.RAPID)
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_RAPID)
    adjust(world, uid, load(world, uid))
    target = hero.get_row(world, hid) or target
    return {"lv": int(target["level"]), "exp": int(target["exp"])}


@rpc("train.getCDTime")
def get_cd_time(session: Session) -> int:
    row = load(session.world, _uid(session))
    return max(int(row["cd_time"]) - int(time.time()), 0)


@rpc("train.clearCDByGold")
def clear_cd_by_gold(session: Session) -> int | str:
    world, uid = session.world, _uid(session)
    row = load(world, uid)
    gold = math.ceil(max(int(row["cd_time"]) - int(time.time()), 0) / int(world.table("TRAIN_ROOM")["gold_per_cd"]))
    if gold <= 0:
        return 0
    if not user.add_resource(world, uid, "gold_num", -gold):
        return "err"
    row.update(cd_status=RAPID_FREE, cd_time=int(time.time()))
    save(world, row)
    return gold
