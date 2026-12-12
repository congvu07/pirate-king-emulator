"""Idle training, "Tu luyện" (``rpcfw/module/practice``; client ``UserHookOn``): the main character gains experience
while time passes, ``4 × level`` per minute, for 8 hours from the last collection (12 / 24 hours once the VIP modes
are bought). Collecting (``fetchExp``) adds it and starts a new period.

* Switch 14 (``SwitchDef::PRACTISE``) opens it; the first look creates the row with a full 8 hours already done.
* Acceleration: half an hour of experience at once, which also shortens the period by half an hour; the n-th of
  the day (counted from 4:00) costs n gold, up to ``VIP.accelerate_times`` a day.
* ``openVipFullDayMode``: first 12 hours, then 24 (``VIP.day_mode_open`` gold); it collects first.
* A level-up of the main character while training banks the experience so far at the old level
  (``EnPractice::changePracticeEfficiency``).

A running festival multiplies the experience (``festival_practice``).
"""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import hero, switch, user

TABLE = "t_practice"
FIELDS = ["uid", "exp", "lv", "lv_change_time", "start_time", "open_full_day", "acc_times", "acc_times_after_lv",
          "total_acc_times", "last_acc_time"]
#: ``PracticeConf``
REFRESH_TIME = 14400
FULL_DAY_TIME, HALF_DAY_TIME, NORMAL_MODE_TIME = 86400, 43200, 28800
ACC_TIME = 1800
MINUTE_TIME, MINUTE_EXP = 60, 4
EIGHT_HOURS_MIN, HALF_HOUR_MIN = 480, 30


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def load(world: World, uid: int) -> dict[str, Any]:
    """``MyPractice::__construct``: the row, created when the switch is open; ``fake`` otherwise."""
    rows = world.database.select(TABLE, FIELDS, [("uid", "=", uid), ("status", "!=", 0)])
    if rows:
        return {k: int(v) for k, v in rows[0].items()}
    if not switch.is_open(world, uid, switch.PRACTISE):
        raise RpcError("fake", "idle training is not open")
    now = int(time.time())
    level = user.master_level(world, uid)
    row = {"uid": uid, "exp": level * MINUTE_EXP * EIGHT_HOURS_MIN, "lv": level, "lv_change_time": now,
           "start_time": now - NORMAL_MODE_TIME, "open_full_day": 0, "acc_times": 0, "acc_times_after_lv": 0,
           "total_acc_times": 0, "last_acc_time": 0}
    world.database.insert(TABLE, {**row, "status": 1})
    return row


def save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: v for k, v in row.items() if k != "uid"}, [("uid", "=", row["uid"])])


def _period(row: dict[str, Any]) -> int:
    return {1: HALF_DAY_TIME, 2: FULL_DAY_TIME}.get(int(row["open_full_day"]), NORMAL_MODE_TIME)


def left_seconds(row: dict[str, Any], now: int | None = None) -> int | None:
    """``isPracticing``: seconds left in the period, None when it is over."""
    now = int(time.time()) if now is None else now
    length = _period(row) - int(row["total_acc_times"]) * ACC_TIME
    if now - int(row["start_time"]) >= length:
        return None
    return length - (now - int(row["start_time"]))


def calculate_exp(world: World, row: dict[str, Any], now: int | None = None) -> int:
    """``calculateExp``: experience since the last level change, up to the end of the period (times the festival's
    ``festival_practice``)."""
    if int(row["start_time"]) == 0:
        return 0
    now = int(time.time()) if now is None else now
    end = min(now, int(row["start_time"]) + _period(row) - int(row["total_acc_times"]) * ACC_TIME)
    seconds = abs(end - int(row["lv_change_time"]))
    from .copy import _festival_override

    exp = int(seconds * MINUTE_EXP * int(row["lv"]) / MINUTE_TIME)
    return int(exp * _festival_override(world, "festival_practice"))


def _today_acc_times(row: dict[str, Any]) -> int:
    if not is_same_day(int(row["last_acc_time"]), REFRESH_TIME):
        row["last_acc_time"] = 0
        row["acc_times"] = 0
    return int(row["acc_times"])


def info(world: World, uid: int) -> dict[str, Any]:
    row = load(world, uid)
    _today_acc_times(row)
    return row


def on_master_level(world: World, uid: int, level: int) -> None:
    """``EnPractice::changePracticeEfficiency``: from a level-up of the main character."""
    if not switch.is_open(world, uid, switch.PRACTISE):
        return
    row = load(world, uid)
    if left_seconds(row) is None:
        return
    row["exp"] = int(row["exp"]) + calculate_exp(world, row)
    row["lv"] = level
    row["lv_change_time"] = int(time.time())
    save(world, row)


def last_seconds(world: World, uid: int) -> int:
    """``EnPractice::getPracticeLastSec`` (``user.getUser``'s ``practice_last_time``): -1 while closed."""
    if not switch.is_open(world, uid, switch.PRACTISE):
        return -1
    return left_seconds(load(world, uid)) or 0


@rpc("practice.getUserPracticeInfo")
def get_user_practice_info(session: Session) -> dict[str, Any]:
    row = info(session.world, _uid(session))
    save(session.world, row)
    return {**row, "totalExp": calculate_exp(session.world, row) + int(row["exp"])}


def _fetch(world: World, uid: int) -> dict[str, int]:
    row = info(world, uid)
    exp = int(row["exp"]) + calculate_exp(world, row)
    now = int(time.time())
    row.update(exp=0, lv=user.master_level(world, uid), lv_change_time=now, start_time=now, total_acc_times=0)
    save(world, row)
    if exp > 0:
        master = hero.master_row(world, uid)
        hero.add_exp(world, master, exp, int(master["level"]))
    from . import achievements

    achievements.notify(world, uid, achievements.PRACTICE_TOTAL_EXP, exp)
    master = hero.master_row(world, uid)
    return {"exp": int(master["exp"]), "lv": int(master["level"])}


@rpc("practice.fetchExp")
def fetch_exp(session: Session) -> dict[str, int]:
    return _fetch(session.world, _uid(session))


def _accelerate(world: World, uid: int) -> bool:
    row = info(world, uid)
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    if int(row["acc_times"]) >= int(world.table("VIP")[vip]["accelerate_times"]):
        raise RpcError("fake", "no acceleration left today")
    gold = int(row["acc_times"])
    if int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) < gold:
        raise RpcError("fake", "not enough gold")
    left = left_seconds(row)
    if left is None:
        raise RpcError("fake", "not training")
    if left < ACC_TIME:
        return False
    user.add_resource(world, uid, "gold_num", -gold)
    row["acc_times"] = _today_acc_times(row) + 1
    row["last_acc_time"] = int(time.time())
    row["total_acc_times"] = int(row["total_acc_times"]) + 1
    row["exp"] = int(row["exp"]) + MINUTE_EXP * int(row["lv"]) * HALF_HOUR_MIN
    save(world, row)
    return True


@rpc("practice.accelerate")
def accelerate(session: Session) -> str:
    return "ok" if _accelerate(session.world, _uid(session)) else "err"


@rpc("practice.accelerateByTimes")
def accelerate_by_times(session: Session, times: Any) -> int:
    world, uid = session.world, _uid(session)
    count = 0
    for _ in range(int(times)):
        if not _accelerate(world, uid):
            break
        count += 1
    return count


@rpc("practice.openVipFullDayMode")
def open_vip_full_day_mode(session: Session) -> dict[str, int] | str:
    world, uid = session.world, _uid(session)
    row = info(world, uid)
    level = int(row["open_full_day"])
    if level >= 2:
        return "err"
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    prices = world.table("VIP")[vip].get("day_mode_open") or {}
    price = int(prices.get(level) or 0) if isinstance(prices, dict) else 0
    if not price:
        raise RpcError("fake", "this VIP level cannot open the mode")
    if not user.add_resource(world, uid, "gold_num", -price):
        raise RpcError("fake", "not enough gold")
    result = _fetch(world, uid)
    row = load(world, uid)
    row["open_full_day"] = level + 1
    save(world, row)
    return result
