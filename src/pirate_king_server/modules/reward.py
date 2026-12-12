"""Rewards (``rpcfw/module/reward``): the 7-day sign-in and the online gold gift.

* Sign-in (``REWARD_SIGN``): one sign a game day; consecutive days walk the 7 steps (then start again), a missed day
  goes back to step 1. Each step gives a ``REWARD_ONLINE_LIB`` reward. Once signed today, a character of the next
  table's level may move to it (``signUpgrade``), starting its steps again.
* Online gold (``getRewardGold``): one gift a day from ``RewardGoldConf`` (100000 gold, then nothing twice).
  🧪 rpcfw recorded it as a top-up order (raising the VIP level); here only the gold is given.

``reward_by_id`` / ``give`` (``RewardUtil``) pay ``REWARD_ONLINE_LIB`` rewards for other modules.
"""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import bag, user

SIGN_TABLE, GOLD_TABLE = "t_reward_sign", "t_reward_gold"
SECONDS_DAY = 86400
#: ``RewardType``
BELLY, EXPERIENCE, GOLD, EXECUTION, ITEM, BELLY_MUL_LEVEL, EXPERIENCE_MUL_LEVEL, PRESTIGE = range(1, 9)
ITEM_MULTI, JEW_ENERGY, JEW_ELEMENT, GEM_CARVED = 20, 21, 22, 23
#: ``RewardGoldConf::$REWARD_GOLD_NUM``
REWARD_GOLD_NUM = [100000, 0, 0]


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def give(world: World, uid: int, rewards: Any, tmp_bag: bool = False) -> dict[str, Any]:
    """``RewardUtil::reward``: pay a list of ``{type, value}``; answers the totals (and changed bag grids)."""
    result: dict[str, Any] = {}
    the_bag = None

    def add(key: str, column: str, value: int) -> None:
        user.add_resource(world, uid, column, value)
        result[key] = result.get(key, 0) + value

    entries = rewards.values() if isinstance(rewards, dict) else rewards
    for entry in entries:
        kind, raw = int(entry["type"]), entry["value"]
        if kind == BELLY:
            add("belly", "belly_num", int(raw))
        elif kind == EXPERIENCE:
            add("experience", "experience_num", int(raw))
        elif kind == GOLD:
            add("gold", "gold_num", int(raw))
        elif kind == EXECUTION:
            user.add_execution(world, uid, int(raw))
            result["execution"] = result.get("execution", 0) + int(raw)
        elif kind == BELLY_MUL_LEVEL:
            add("belly", "belly_num", int(raw) * user.master_level(world, uid))
        elif kind == EXPERIENCE_MUL_LEVEL:
            add("experience", "experience_num", int(raw) * user.master_level(world, uid))
        elif kind == PRESTIGE:
            add("prestige", "prestige_num", int(raw))
        elif kind in (ITEM, ITEM_MULTI):
            template_id, num = (int(raw), 1) if kind == ITEM else (int(x) for x in str(raw).split("|"))
            the_bag = the_bag or bag.Bag(world, uid)
            if not template_id or not num or not the_bag.add_by_template(template_id, num, tmp_bag):
                raise RpcError("fake", "bag full")
        elif kind in (JEW_ENERGY, JEW_ELEMENT):
            from . import jewelry

            key = "energy" if kind == JEW_ENERGY else "element"
            jewelry.add_stones(world, uid, **{key: int(raw)})
            result[f"jew_{key}"] = result.get(f"jew_{key}", 0) + int(raw)
        elif kind == GEM_CARVED:
            from . import cruise

            cruise.add_carved_stone(world, uid, int(raw))
            result["gem_carved"] = result.get("gem_carved", 0) + int(raw)
        else:
            raise RpcError("fake", f"unknown reward type {kind}")
    if the_bag is not None:
        result["grid"] = the_bag.update()
    return result


def reward_by_id(world: World, uid: int, reward_id: int, tmp_bag: bool = False) -> dict[str, Any]:
    """``RewardUtil::rewardById``"""
    return give(world, uid, world.table("REWARD_ONLINE_LIB")[reward_id], tmp_bag)


# -- sign-in --------------------------------------------------------------------------------------------------------
def _total_steps(world: World) -> int:
    return len(next(iter(world.table("REWARD_SIGN").values()))["reward_id"])


def sign_row(world: World, uid: int) -> dict[str, Any]:
    """``RewardSignLogic::get_`` (made on first use, as if signed the day before at the last step)."""
    fields = ["sign_time", "step", "id", "upgrade_time"]
    row = world.database.select_one(SIGN_TABLE, fields, [("uid", "=", uid)])
    if row is None:
        row = {"sign_time": int(time.time()) - SECONDS_DAY, "step": _total_steps(world),
               "id": int(next(iter(world.table("REWARD_SIGN")))), "upgrade_time": 0}
        world.database.insert(SIGN_TABLE, {"uid": uid, **row})
    return {k: int(v) for k, v in row.items()}


def _in_time(world: World, sign_id: int) -> bool:
    event = world.table("REWARD_SIGN").get(sign_id)
    return event is not None and int(event["begin"]) <= time.time() <= int(event["end"])


@rpc("reward.sign")
def sign(session: Session, step: Any) -> dict[str, Any]:
    world, uid, step = session.world, _uid(session), int(step)
    row = sign_row(world, uid)
    if not _in_time(world, row["id"]):
        return {"ret": "out_of_date", "reward": []}
    if is_same_day(row["sign_time"]):
        return {"ret": "signed", "reward": []}
    if is_same_day(row["sign_time"] + SECONDS_DAY):
        row["step"] = row["step"] + 1 if row["step"] < _total_steps(world) else 1
    else:
        row["step"] = 1
    if step != row["step"]:
        return {"ret": "step", "reward": []}
    row["sign_time"] = int(time.time())
    reward_id = int(world.table("REWARD_SIGN")[row["id"]]["reward_id"][step])
    reward = reward_by_id(world, uid, reward_id)
    world.database.update(SIGN_TABLE, row, [("uid", "=", uid)])
    return {"ret": "ok", "reward": reward}


@rpc("reward.signUpgrade")
def sign_upgrade(session: Session) -> dict[str, Any]:
    """Move to the next sign-in table (better rewards) once its level is reached; only after today's sign."""
    world, uid = session.world, _uid(session)
    row = sign_row(world, uid)
    following = world.table("REWARD_SIGN").get(row["id"] + 1)
    if following is None or user.master_level(world, uid) < int(following["level"]):
        raise RpcError("fake", "no better sign-in table yet")
    if not is_same_day(row["sign_time"]):
        raise RpcError("fake", "sign today first")
    now = int(time.time())
    update = {"id": row["id"] + 1, "upgrade_time": now, "sign_time": now - SECONDS_DAY, "step": _total_steps(world)}
    world.database.update(SIGN_TABLE, update, [("uid", "=", uid)])
    return {"ret": "ok", "res": update}


# -- online gold ----------------------------------------------------------------------------------------------------
@rpc("reward.getRewardGold")
def get_reward_gold(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    row = world.database.select_one(GOLD_TABLE, ["reward_time", "step"], [("uid", "=", uid)])
    if row is None:
        row = {"reward_time": 0, "step": 0}
        world.database.insert(GOLD_TABLE, {"uid": uid, **row})
    step, last = int(row["step"]), int(row["reward_time"])
    if step >= len(REWARD_GOLD_NUM):
        return {"ret": "step", "res": []}
    if is_same_day(last):
        return {"ret": "rewarded", "res": []}
    user.add_resource(world, uid, "gold_num", REWARD_GOLD_NUM[step])
    world.database.update(GOLD_TABLE, {"reward_time": int(time.time()), "step": step + 1}, [("uid", "=", uid)])
    fields = user.get_fields(world, uid, ["gold_num", "vip"])
    return {"ret": "ok", "res": {"gold_num": int(fields["gold_num"]), "vip": int(fields["vip"]),
                                 "charge_gold": sum(REWARD_GOLD_NUM[:step + 1])}}


# -- monthly daily sign (``rewardDailySign``) -----------------------------------------------------------------------
DAILY_TABLE = "t_reward_dailysign"
FILL_SIGN_GOLD = 50


def _daily_event(world: World) -> tuple[int, Any] | None:
    now = time.time()
    for event_id, event in world.table("REWARD_SIGNDAY").items():
        if int(event["begin"]) <= now <= int(event["end"]):
            return int(event_id), event
    return None


def _daily_row(world: World, uid: int) -> dict[str, Any]:
    fields = ["acc_sign_time", "acc_fillsign_time", "used_fill_sign_times", "va_signInfo"]
    row = world.database.select_one(DAILY_TABLE, fields, [("uid", "=", uid)])
    if row is None:
        row = {"acc_sign_time": 0, "acc_fillsign_time": 0, "used_fill_sign_times": 0,
               "va_signInfo": {"sign": [], "reward": {}, "oldsign": [], "oldreward": {}}}
        world.database.insert(DAILY_TABLE, {"uid": uid, **row})
    va = dict(row["va_signInfo"] or {})
    for key in ("sign", "oldsign"):
        value = va.get(key) or []
        va[key] = [str(d) for d in (value.values() if isinstance(value, dict) else value)]
    for key in ("reward", "oldreward"):
        va[key] = {int(k): int(v) for k, v in dict(va.get(key) or {}).items()}
    row["va_signInfo"] = va
    for key in fields[:-1]:
        row[key] = int(row[key])
    return row


def _daily_save(world: World, uid: int, row: dict[str, Any]) -> None:
    world.database.update(DAILY_TABLE, row, [("uid", "=", uid)])


@rpc("reward.getDailySignInfo")
def get_daily_sign_info(session: Session) -> dict[str, Any]:
    """The days signed this event (and the last event's), and the rewards taken; a new event starts afresh."""
    world, uid = session.world, _uid(session)
    row = _daily_row(world, uid)
    running = _daily_event(world)
    begin = int(running[1]["begin"]) if running else 0
    if (row["acc_sign_time"] and row["acc_fillsign_time"]
            and (row["acc_sign_time"] < begin or row["acc_fillsign_time"] < begin)):
        va = row["va_signInfo"]
        row = {"acc_sign_time": 0, "acc_fillsign_time": 0, "used_fill_sign_times": 0,
               "va_signInfo": {"oldsign": va["sign"], "sign": [], "oldreward": va["reward"], "reward": {}}}
        _daily_save(world, uid, row)
    return {"used_fill_sign_times": row["used_fill_sign_times"], "va_signInfo": row["va_signInfo"]}


@rpc("reward.dailySign")
def daily_sign(session: Session) -> str:
    world, uid = session.world, _uid(session)
    row = _daily_row(world, uid)
    today = time.strftime("%Y%m%d", time.localtime(time.time() - 14400))
    if today not in row["va_signInfo"]["sign"]:
        row["va_signInfo"]["sign"].append(today)
        row["acc_sign_time"] = int(time.time())
        _daily_save(world, uid, row)
    return "ok"


@rpc("reward.dailyFillSign")
def daily_fill_sign(session: Session, date: Any) -> str:
    """Sign a missed day for 50 gold."""
    world, uid, date = session.world, _uid(session), str(date)
    row = _daily_row(world, uid)
    if date not in row["va_signInfo"]["sign"]:
        if not user.add_resource(world, uid, "gold_num", -FILL_SIGN_GOLD):
            raise RpcError("fake", "not enough gold")
        row["va_signInfo"]["sign"].append(date)
        row["acc_fillsign_time"] = int(time.time())
        row["used_fill_sign_times"] += 1
        _daily_save(world, uid, row)
    return "ok"


@rpc("reward.dailySignReward")
def daily_sign_reward(session: Session, event: Any, step: Any) -> dict[str, Any]:
    """Take the reward for ``step`` days signed, of this event (2) or the last one (1).
    🧪 rpcfw trusted the client: here the days must have been signed and the reward not yet taken."""
    world, uid, event, step = session.world, _uid(session), int(event), int(step)
    running = _daily_event(world)
    if running is None or event not in (1, 2):
        raise RpcError("fake", "no daily sign event running")
    event_id = running[0] - 1 if event == 1 else running[0]
    prizes = (world.table("REWARD_SIGNDAY").get(event_id) or {}).get("signmenuprize") or {}
    row = _daily_row(world, uid)
    va = row["va_signInfo"]
    days, taken = (va["oldsign"], va["oldreward"]) if event == 1 else (va["sign"], va["reward"])
    if step not in prizes or step in taken or len(days) < step:
        raise RpcError("fake", "this reward cannot be taken")
    taken[step] = step
    result = reward_by_id(world, uid, int(prizes[step]))
    _daily_save(world, uid, row)
    return {"ret": "ok", **result}


#: ``MailTemplateID::GIFT_ITEM``
MAIL_GIFT_ITEM = 1101
#: 🧪 the most items one code may ask for
GIFT_CODE_MAX = 9999


@rpc("reward.getGiftByCode")
def get_gift_by_code(session: Session, code: Any) -> dict[str, Any]:
    """``Reward::getGiftByCode``: on this server a code is ``<item template id>*<number>`` and mails those items
    (the operator's item cheat; the gift-code table it replaced was commented out). 🧪 Codes that are not of that
    form, unknown items and numbers over 9999 are refused (rpcfw failed in PHP); items past a mail's five go in more
    mails."""
    from . import item, mail

    world, uid = session.world, _uid(session)
    parts = str(code).strip().split("*")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return {"ret": "err", "reward": [], "info": "invalid code"}
    template_id, num = int(parts[0]), int(parts[1])
    if template_id not in world.table("ITEMS") or not 0 < num <= GIFT_CODE_MAX:
        return {"ret": "err", "reward": [], "info": "invalid code"}
    ids = item.add(world, template_id, num, uid)
    for start in range(0, len(ids), mail.MAX_ITEMS):
        chunk = ids[start:start + mail.MAX_ITEMS]
        data: list[Any] = [""]
        for item_id in chunk:
            row = item.get(world, item_id)
            if row is not None:
                data.append({"item_template_id": int(row["item_template_id"]), "item_number": int(row["item_num"])})
        mail.send_items(world, uid, chunk, MAIL_GIFT_ITEM, data)
    return {"ret": "ok", "reward": {"belly": 0, "gold": 0}, "info": ""}


# -- spring festival welfare (``SpringFestivalWelfareLogic``; ``t_reward_sprfestwelfare``) ----------------------------
SPRFEST_TABLE = "t_reward_sprfestwelfare"
#: ``$REWARD_MASK`` / ``$REWARD_DAY_MAX``: all seven gifts taken starts the week again
SPRFEST_MASK, SPRFEST_DAYS = 0xFE, 7


def _sprfest_running(world: World) -> bool:
    conf = world.table("REWARD_SPRFEST_WELFARE")
    return int(conf["begin_time"]) <= time.time() <= int(conf["end_time"])


def _sprfest_row(world: World, uid: int) -> dict[str, int]:
    """``getInfo`` / ``login``: the row (made on first use, day 1); a new game day counts one more login day."""
    where = [("uid", "=", uid)]
    row = world.database.select_one(SPRFEST_TABLE, ["day", "day_time", "recieve"], where)
    now = int(time.time())
    if row is None:
        info = {"day": 1, "day_time": now, "recieve": 0}
        world.database.insert(SPRFEST_TABLE, {"uid": uid, **info})
        return info
    info = {k: int(v) for k, v in row.items()}
    changed = False
    if info["day_time"] < int(world.table("REWARD_SPRFEST_WELFARE")["begin_time"]):  # from an earlier event
        info.update(day=0, recieve=0)
        changed = True
    if not is_same_day(info["day_time"]):
        info["day"] += 1
        info["day_time"] = now
        changed = True
    if changed:
        world.database.update(SPRFEST_TABLE, info, where)
    return info


def sprfest_login(world: World, uid: int) -> None:
    """``SpringFestivalWelfareLogic::login``: count the login day."""
    if _sprfest_running(world):
        _sprfest_row(world, uid)


@rpc("reward.getSprFestWelfareInfo")
def get_sprfest_welfare_info(session: Session) -> dict[str, Any]:
    """``Reward::getSprFestWelfareInfo``: ``{day, recieve (bit per gift taken), ret}``"""
    world = session.world
    if not _sprfest_running(world):
        raise RpcError("fake", "spring festival welfare not running")
    info = _sprfest_row(world, _uid(session))
    return {"day": info["day"], "recieve": info["recieve"], "ret": "ok"}


@rpc("reward.recieveSprFestWelfare")
def recieve_sprfest_welfare(session: Session, gift_index: Any) -> dict[str, Any]:
    """``recieveSprFestWelfare``: gift ``gift_index`` (1-7) once its login day is reached; taking the seventh of a
    week takes 7 days off the count and starts again (the answer then carries ``day`` and ``recieve``)."""
    world, uid, index = session.world, _uid(session), int(gift_index)
    conf = world.table("REWARD_SPRFEST_WELFARE")
    if not _sprfest_running(world):
        raise RpcError("fake", "spring festival welfare not running")
    if not 1 <= index <= int(conf["prize_size_max"]):
        raise RpcError("fake", f"bad welfare index {index}")
    info = _sprfest_row(world, uid)
    prize = conf["prize_data"][index]
    if int(prize["day"]) > info["day"] or info["recieve"] & (1 << index):
        return {"ret": "err"}
    reward_id = int(prize["item"])
    if reward_id not in world.table("REWARD_ONLINE_LIB"):
        raise RpcError("fake", f"invalid reward id {reward_id}")
    mask = info["recieve"] | (1 << index)
    if mask & SPRFEST_MASK == SPRFEST_MASK:
        if info["day"] < SPRFEST_DAYS:
            raise RpcError("fake", f"welfare day {info['day']}")
        info["day"] -= SPRFEST_DAYS
        mask = 0
    world.database.update(SPRFEST_TABLE, {"day": info["day"], "day_time": int(time.time()), "recieve": mask},
                          [("uid", "=", uid)])
    ret: dict[str, Any] = dict(reward_by_id(world, uid, reward_id, True))
    if mask == 0:
        ret.update(day=info["day"], recieve=mask)
    ret["ret"] = "ok"
    return ret
