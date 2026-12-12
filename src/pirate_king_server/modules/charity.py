"""Welfare (``rpcfw/module/charity``; ``t_charity``): salaries and the recharge chests.

* VIP salary (``fetchVipSalary``): once a game day, the VIP level's ``VIP_SALARY`` prize (none at VIP 0).
* Prestige salary (``fetchPresigeSalary``): once a game day, belly by prestige (``PRESTIGE_SALARY``: the first tier
  whose ``next_exp`` is above the character's prestige).
* Bounty salary (``AchievementsLogic::fetchSalary``, part of ``onClicktoFetchSalary``): once a game day, belly by
  bounty points (``SALARY``: the achievements' points × 10,000).
* Recharge chests (``fetchCharity``): 8 chests for 100,000 to 999,999 gold charged in all (``t_bbpay_gold``), each
  once (bits of ``prize_id``). They are open for 30 days from ``CHARGING_REWARD.all_start_time``, which this server
  set to 2099, so always.

As in rpcfw, the prizes' "experience per level" pays belly (``fetchPrize`` added ``experience_lv`` to belly).
A chest taken is announced in world chat. The bounty salary's activity and festival points are counted where it is
paid (``achievements``).
"""

from __future__ import annotations

import logging
import time
from typing import Any

from ..rpc import Session, rpc
from ..util import is_same_day
from ..world import World
from . import bag, item, user

log = logging.getLogger(__name__)

TABLE = "t_charity"
FIELDS = ["uid", "prize_id", "salary_time", "prestige_salary_time", "va_charity_info"]
#: ``CharityDef``
CASE_BITS = [1, 2, 4, 8, 16, 32, 64, 128]
REFRESH_TIME = 14400
LAST_TIME = 2592000
TYPE_INDEX = {1: "belly", 2: "experience", 3: "gold", 4: "execution", 6: "belly_lv", 7: "experience_lv",
              8: "prestige"}
TYPE_ITEM = 9


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def load(world: World, uid: int) -> dict[str, Any]:
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        row = {"uid": uid, "prize_id": 0, "salary_time": 0, "prestige_salary_time": 0, "va_charity_info": {}}
        world.database.insert(TABLE, {**row, "status": 1})
    return dict(row)


def _save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: row[k] for k in FIELDS[1:]}, [("uid", "=", row["uid"])])


@rpc("charity.getCharityInfo")
def get_charity_info(session: Session) -> dict[str, Any]:
    return load(session.world, _uid(session))


def _prize(world: World, prize_id: int) -> dict[str, Any]:
    """``findPrizeByID``"""
    prize: dict[str, Any] = {k: 0 for k in TYPE_INDEX.values()}
    prize["item"] = []
    for entry in dict(world.table("REWARD_ONLINE_LIB")[prize_id]).values():
        kind = int(entry["type"])
        if kind == TYPE_ITEM:
            items = [{"item_id": int(t), "item_num": int(n)} for t, n in
                     (pair.split("|") for pair in str(entry["value"]).split(",")) if t]
            # 🧪 The 2022 data put three wearables the server has no template for (1110001-1110003, only in the
            # client's itemconfig.xml) in recharge chests 5-8; rpcfw failed the whole chest. They are left out.
            missing = [i["item_id"] for i in items if i["item_id"] not in world.table("ITEMS")]
            if missing:
                log.warning("prize %d: items %s have no template, left out", prize_id, missing)
            prize["item"] = [i for i in items if i["item_id"] not in missing]
        elif kind in TYPE_INDEX:
            prize[TYPE_INDEX[kind]] = int(entry["value"])
    return prize


class _Full(Exception):
    pass


def _pay(world: World, uid: int, prize: dict[str, Any]) -> dict[int, dict[str, Any]] | str:
    """``fetchPrize``: the items (into the temporary bag when full), then the resources; ``err`` with nothing given
    when even the temporary bag is full."""
    try:
        with world.database.transaction():
            the_bag = bag.Bag(world, uid)
            for entry in prize["item"]:
                if not entry["item_num"]:
                    break
                if not the_bag.add_items(item.add(world, entry["item_id"], entry["item_num"], uid), True):
                    raise _Full
            level = user.master_level(world, uid)
            user.add_resource(world, uid, "belly_num", prize["belly"] + (prize["belly_lv"] + prize["experience_lv"])
                              * level)
            user.add_resource(world, uid, "experience_num", prize["experience"])
            user.add_resource(world, uid, "gold_num", prize["gold"])
            user.add_execution(world, uid, prize["execution"])
            user.add_resource(world, uid, "prestige_num", prize["prestige"])
            return the_bag.update()
    except _Full:
        return "err"


def _charged_gold(world: World, uid: int) -> int:
    charged = world.database.conn.execute("SELECT SUM(gold_num) FROM t_bbpay_gold WHERE uid = ?", (uid,)).fetchone()
    return int(charged[0] or 0)


@rpc("charity.fetchCharity")
def fetch_charity(session: Session, case_id: Any) -> Any:
    world, uid = session.world, _uid(session)
    case_id = int(case_id)
    rewards = world.table("CHARGING_REWARD")
    if time.time() >= int(rewards["all_start_time"]) + LAST_TIME:
        return "err"
    row = load(world, uid)
    if not 0 <= case_id < len(CASE_BITS) or not rewards.get(case_id) or \
            int(rewards[case_id]["gold_num"]) > _charged_gold(world, uid) or row["prize_id"] & CASE_BITS[case_id]:
        return "err"
    grids = _pay(world, uid, _prize(world, int(rewards[case_id]["prize_id"])))
    if grids == "err":
        return "err"
    row["prize_id"] = int(row["prize_id"]) + CASE_BITS[case_id]
    _save(world, row)
    from . import chat_template

    chat_template.charity(world, uid, case_id + 1)  # ChatTemplate::sendWorldCharity1-8
    return {"bag": grids, "prized_id": row["prize_id"]}


def _vip_salary(world: World, uid: int) -> Any:
    row = load(world, uid)
    if is_same_day(int(row["salary_time"]), REFRESH_TIME):
        return "err"
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    salary = world.table("VIP_SALARY").get(vip)
    if not salary or not int(salary["prize_id"] or 0):
        return "err"
    grids = _pay(world, uid, _prize(world, int(salary["prize_id"])))
    if grids == "err":
        return "err"
    row["salary_time"] = int(time.time())
    _save(world, row)
    return grids


def _tier(table: Any, points: int) -> int:
    """The salary of the first tier whose ``next_exp`` is above ``points`` (the last one past them all)."""
    belly = 0
    for tier in (table.values() if isinstance(table, dict) else table):
        belly = int(tier["num"])
        if int(tier["next_exp"]) > points:
            break
    return belly


def _prestige_salary(world: World, uid: int) -> str:
    row = load(world, uid)
    if is_same_day(int(row["prestige_salary_time"]), REFRESH_TIME):
        return "err"
    prestige = int(user.get_fields(world, uid, ["prestige_num"])["prestige_num"])
    row["prestige_salary_time"] = int(time.time())
    _save(world, row)
    user.add_resource(world, uid, "belly_num", _tier(world.table("PRESTIGE_SALARY"), prestige))
    return "ok"


def _bounty_salary(world: World, uid: int) -> str:
    """``AchievementsLogic::fetchSalary``: the bounty points' ``SALARY`` tier."""
    if is_same_day(int(user.get_fields(world, uid, ["last_salary_time"])["last_salary_time"]), REFRESH_TIME):
        return "err"
    world.database.update(user.TABLE, {"last_salary_time": int(time.time())}, [("uid", "=", uid)])
    from . import achievements

    user.add_resource(world, uid, "belly_num", achievements.salary_belly(world, uid))
    return "ok"


@rpc("charity.fetchVipSalary")
def fetch_vip_salary(session: Session) -> Any:
    return _vip_salary(session.world, _uid(session))


@rpc("charity.fetchPresigeSalary")
def fetch_presige_salary(session: Session) -> str:
    return _prestige_salary(session.world, _uid(session))


@rpc("charity.onClicktoFetchSalary")
def on_click_to_fetch_salary(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    return {"PresigeSalary": _prestige_salary(world, uid), "bountySalary": _bounty_salary(world, uid),
            "VipSalary": _vip_salary(world, uid)}
