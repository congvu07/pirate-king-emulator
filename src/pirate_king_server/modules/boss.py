"""World boss (``rpcfw/module/boss``; ``t_boss``, ``t_boss_attack``, ``BOSS``, ``BOSS_REWARD``).

Each ``BOSS`` row is a boss with its own scene (a town whose id is the boss id) and a daily window (boss 15 at
15:30-15:45, boss 16 at 21:00-21:15). In the window players enter the scene and attack every ``FREEZE_TIME`` seconds
(30 s less after ``subCdTime``); each attack is a battle of ``BATTLE_ROUND`` rounds against the boss's remaining hp
and pays belly/experience/prestige by the player's level. Inspiring (experience, may fail; or gold) raises the
attack ratios; reviving (VIP 6, gold) attacks without waiting. The damage ranking pays by place (``BOSS_REWARD``),
times 1.1 / 1.05 / 1.0 for the factions ranked 1st / 2nd / 3rd by damage, with notice mails 901-905; the killer
gets the place-0 reward too. The boss's level rises by one after a kill and drops by one otherwise.

🧪 rpcfw ran the boss on timers (``bossComing``, ``bossStart``, ``rewardForTimer``, ``bossEnd``). Here the same
steps run when a boss call comes after their time: the round's ranking is paid once its window has ended (a
marker in ``t_emu_meta`` keeps it from being paid twice) and the next round is set up ``BOSS_END_TIME_SHIFT``
seconds later. The first round is the one running when the boss is first used (rpcfw skipped a running one).
Kill rewards are paid at once (rpcfw: 3 s later). A login runs what is due (``run_due``), which then sets a timer
for the next step: the "coming" and "start" chat notices go out on time, and an ended round is paid even when
nobody calls the boss.

The boss bot (``setBossBot``, VIPs whose ``boss_atk_gold`` is set) attacks for an absent player: from an hour after
a round until 5 minutes before the next one it can be set, with or without paying ``SUB_CDTIME_REQ_GOLD`` per
shortened wait. When the round ends (kill or time) each bot fights the boss twice; the mean damage times the
attacks the round's length allowed (one per 50 s, or 20 s while gold lasts) pays the per-attack belly, experience
and prestige, and the place it would have had (four places lower, ``BOSS_BOT_ORDER_EXCURSION``) its ranking
reward; mail 906 / 907. The bot's damage neither hurts the boss nor ranks. A player's own attack in the round
clears the bot, as rpcfw. After an attack the attacker is put back at the scene's entrance (``town.transport``).
The coming / start notices, drops, the kill and the top three are announced in chat.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from datetime import datetime
from typing import Any

from ..battle import creature
from ..battle.hero import user_formation
from ..rpc import RpcError, Session, rpc
from ..world import World
from . import battle, chat_template, city, item, user

BOSS_TABLE = "t_boss"
ATTACK_TABLE = "t_boss_attack"
#: ``GameConf::BOSS_OFFSET``
BOSS_OFFSET = 0
#: ``BattleType::BOSS``
BATTLE_TYPE_BOSS = 11
#: ``BossDef::FLAGS_*``
FLAGS_SUB_CD_TIME, FLAGS_BOT, FLAGS_BOT_SUB_CD_TIME = 1, 2, 4
#: ``BossConfig``
BOSS_SEND_PROBABILITY, BOSS_SEND_MAX_PROBABILITY = 1000, 10000
FREEZE_TIME = 45
BOSS_ATTACK_LIST_MAX_NUM = 10
BOSS_END_TIME_SHIFT = 300
#: ``BossConfig::BOSS_COMING_TIME``: the "boss is coming" notice, before the window
BOSS_COMING_TIME = 300
MAX_INSPIRE_NUM = 10
INSPIRE_REQ_EXPERIENCE = 10
INSPIRE_EXPERIENCE_RAND, INSPIRE_EXPERIENCE_DEC_RAND, INSPIRE_EXPERIENCE_MAX_RAND = 8000, 600, 10000
INSPIRE_REQ_GOLD = 5
SUB_CDTIME, SUB_CDTIME_REQ_GOLD = 30, 10
#: ``BossConfig::BOSS_BOT_*``
BOT_SET_TIME_PRE, BOT_SET_TIME_SUFFIX, BOT_SUB_ATTACK_TIME, BOT_ATTACK_TIME, BOT_ORDER_EXCURSION = 300, 3600, 20, 50, 4
REVIVE_REQ_VIP_LEVEL, REVIVE_REQ_GOLD, REVIVE_REQ_INC_GOLD = 6, 5, 5
INSPIRE_INC_RATIO = 100
PRE_ATTACK_MAX_PRESTIGE, PRE_ATTACK_MIN_PRESTIGE, PRE_ATTACK_PRESTIGE_MODULUS = 20, 5, 50000
GROUP_REWARD_MODULUS = (1.1, 1.05, 1.0)
GROUP_DEFAULT_REWARD_MODULUS = 1.0
BATTLE_ROUND = 20
#: ``SwitchDef::ACTIVE``
SWITCH_ACTIVE = 21
#: ``GroupConf::$GROUP``
GROUPS = (1, 2, 3)
#: ``MailTemplateID::BOSS_*``
MAIL_KILL, MAIL_FIRST, MAIL_SECOND, MAIL_THIRD, MAIL_OTHER = 901, 902, 903, 904, 905
MAIL_BOT, MAIL_BOT_SUB_TIME = 906, 907
#: pushes
PUSH_KILL, PUSH_UPDATE, PUSH_USER_COUNT = "boss.kill", "boss.update", "boss.updateUserCount"
#: session key of the killer flag (``BossDef::BOSS_SESSION_KILLER``)
SESSION_KILLER = "boss.killer"
DAY = 86400
_ATTACK_FIELDS = ["last_attack_time", "attack_hp", "last_inspire_time", "inspire", "revive", "flags"]


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _int(value: Any) -> int:
    return int(float(value or 0))


def _config(world: World, boss_id: int) -> dict[str, Any]:
    row = world.table("BOSS").get(boss_id)
    if row is None:
        raise RpcError("fake", f"invalid boss id {boss_id}")
    return dict(row)


def is_boss_town(world: World, boss_id: int) -> bool:
    return boss_id in world.table("BOSS")


# -- schedule (``TimeInterval::getTimeInterval``) ----------------------------------------------------------------------
def _values(field: Any) -> list[int]:
    items = field.values() if isinstance(field, dict) else (field or [])
    return sorted(_int(v) for v in items)


def _next_day(day: int, end: int, days: list[int], weeks: list[int]) -> int:
    """``getNextDay``: the first day from ``day`` (a midnight) that is in ``days``/``weeks``; 0 if none."""
    for _ in range(1024):
        if end and day > end:
            break
        date = datetime.fromtimestamp(day)
        month_days = _month_days(date)
        if days and weeks:
            if date.day in days and date.isoweekday() in weeks:
                return day
            day += DAY
        elif days:
            for d in days:
                if date.day <= d <= month_days:
                    return day + (d - date.day) * DAY
            day += (month_days - date.day + 1) * DAY
        elif weeks:
            for w in weeks:
                if w >= date.isoweekday():
                    return day + (w - date.isoweekday()) * DAY
            day += (7 - date.isoweekday() + 1) * DAY
        else:
            return day
    return 0


def _month_days(date: datetime) -> int:
    first_next = date.replace(day=1, month=date.month % 12 + 1, year=date.year + date.month // 12)
    return (first_next - date.replace(day=1)).days


def window(world: World, boss_id: int, at: float | None = None) -> tuple[int, int]:
    """``BossUtil::getBossTime``: the window running at ``at`` or the next one; (0, 0) once the event is over."""
    row = _config(world, boss_id)
    now = int(time.time() if at is None else at)
    starts = [v + BOSS_OFFSET for v in _values(row["activity_day_start_times"])]
    ends = [v + BOSS_OFFSET for v in _values(row["activity_day_end_times"])]
    days, weeks = _values(row["activity_day_list"]), _values(row["activity_week_list"])
    start, end = _int(row["activity_start_time"]), _int(row["activity_end_time"])
    if not starts or len(starts) != len(ends):
        raise RpcError("config", f"boss {boss_id} has no daily times")
    today = int(datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    if not start or start < today:
        start = today
    if now > end:
        return 0, 0
    if now < start:
        day = _next_day(start, end, days, weeks)
        return (day + starts[0], day + ends[0]) if day else (0, 0)
    day = _next_day(today, end, days, weeks)
    if day > today:
        return day + starts[0], day + ends[0]
    if day != today:
        return 0, 0
    for s, e in zip(starts, ends, strict=True):
        if day + s <= now < day + e or now < day + s:
            return day + s, day + e
    day = _next_day(today + DAY, end, days, weeks)
    return (day + starts[0], day + ends[0]) if day else (0, 0)


def is_boss_time(world: World, boss_id: int, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    start, end = window(world, boss_id, now)
    return start <= now < end


# -- the boss ----------------------------------------------------------------------------------------------------------
def _army(world: World, boss_id: int) -> tuple[int, dict[str, Any], int]:
    """``getBossArmyId``: (army id, ARMY row, TEAM id)."""
    army_id = _int(_config(world, boss_id)["army_id"])
    army = world.table("ARMY").get(army_id)
    if army is None:
        raise RpcError("config", f"boss {boss_id}: invalid army {army_id}")
    return army_id, army, _int(army["monster_list_id"])


def _formation(world: World, boss_id: int, level: int) -> list[Any]:
    """``getBossFormationInfo``: the boss's team at ``level``."""
    return creature.boss_formation(world.store, _army(world, boss_id)[2], [level] * 9)


def max_hp(world: World, boss_id: int, level: int) -> int:
    """``getBossMaxHp``: the team must hold exactly one creature."""
    fighters = [c for c in _formation(world, boss_id, level) if c is not None]
    if len(fighters) != 1:
        raise RpcError("config", f"boss {boss_id} is not one creature")
    return int(fighters[0].max_hp())


def _meta_key(boss_id: int) -> str:
    return f"boss.paid.{boss_id}"


def _paid(world: World, boss_id: int) -> int:
    row = world.database.conn.execute("SELECT value FROM t_emu_meta WHERE key = ?", (_meta_key(boss_id),)).fetchone()
    return int(row[0]) if row else 0


def _set_paid(world: World, boss_id: int, start: int) -> None:
    world.database.conn.execute("INSERT OR REPLACE INTO t_emu_meta (key, value) VALUES (?, ?)",
                                (_meta_key(boss_id), str(start)))


def boss(world: World, boss_id: int, now: float | None = None) -> dict[str, int]:
    """``BossDAO::getBoss`` after the timers that are due: ``{level, hp, start_time}``."""
    now = int(time.time() if now is None else now)
    config = _config(world, boss_id)
    where = [("boss_id", "=", boss_id)]
    row = world.database.select_one(BOSS_TABLE, ["level", "hp", "start_time"], where)
    if row is None:  # initBoss (🧪 a running window counts)
        level = _int(config["init_level"])
        state = {"level": level, "hp": max_hp(world, boss_id, level), "start_time": window(world, boss_id, now)[0]}
        world.database.insert(BOSS_TABLE, {"boss_id": boss_id, **state})
        return state
    state = {k: _int(v) for k, v in row.items()}
    start = state["start_time"]
    if not start:
        return state
    end = window(world, boss_id, start)[1]
    if now >= end and _paid(world, boss_id) != start:  # rewardForTimer
        _set_paid(world, boss_id, start)
        if state["hp"] > 0:
            _reward_round(world, boss_id, state["level"], start, end)
            reward_bots(world, boss_id, state["level"], start, end, end)
    if now >= end + BOSS_END_TIME_SHIFT:  # bossEnd
        level = state["level"] + (1 if state["hp"] <= 0 else -1)
        level = max(_int(config["min_level"]), min(_int(config["max_level"]), level))
        next_start = window(world, boss_id, now)[0]
        state = {"level": level, "hp": max_hp(world, boss_id, level), "start_time": next_start}
        world.database.update(BOSS_TABLE, state, where)
    return state


# -- rankings ----------------------------------------------------------------------------------------------------------
def _round_where(boss_id: int, start: int, end: int) -> list[tuple[str, str, Any]]:
    return [("boss_id", "=", boss_id), ("attack_hp", ">", 0), ("last_attack_time", ">=", start),
            ("last_attack_time", "<=", end)]


def attack_top(world: World, boss_id: int, start: int, end: int, top: int) -> list[dict[str, Any]]:
    """``getBossAttackHpTop``: ``[{uid, uname, group_id, attack_hp}]``, most damage first."""
    rows = world.database.select(ATTACK_TABLE, ["uid", "uname", "group_id", "attack_hp"],
                                 _round_where(boss_id, start, end), order_by=[("attack_hp", False)], limit=top)
    return [{**r, "uid": _int(r["uid"]), "group_id": _int(r["group_id"]), "attack_hp": _int(r["attack_hp"])}
            for r in rows]


def attack_group(world: World, boss_id: int, start: int, end: int) -> dict[int, int]:
    """``getBossAttackHpGroup``: faction -> its damage."""
    result = {g: 0 for g in GROUPS}
    for row in world.database.select(ATTACK_TABLE, ["group_id", "attack_hp"], _round_where(boss_id, start, end)):
        if _int(row["group_id"]) in result:
            result[_int(row["group_id"])] += _int(row["attack_hp"])
    return result


def attack_list(world: World, boss_id: int, start: int, end: int) -> list[tuple[int, int]]:
    """``getBossAttackListSorted``: (uid, damage), most damage first."""
    return [(r["uid"], r["attack_hp"]) for r in attack_top(world, boss_id, start, end, 1 << 30)]


def _group_modulus(groups: dict[int, int], group_id: int) -> float:
    """``getRewardModulus``"""
    if group_id not in groups:
        return GROUP_DEFAULT_REWARD_MODULUS
    ranked = sorted(groups, key=lambda g: -groups[g])
    return GROUP_REWARD_MODULUS[min(ranked.index(group_id), 2)]


def _reward_row(world: World, boss_id: int, order: int) -> dict[str, Any]:
    """``getBossReward``: the reward for place ``order`` (0: the killer); past the list, its last entry."""
    reward = world.table("BOSS_REWARD")[_int(_config(world, boss_id)["reward_id"])]
    entries = [reward["order_list"][k] for k in sorted(reward["order_list"])]
    for entry in entries:
        if _int(entry["order_low"]) <= order <= _int(entry["order_up"]):
            return dict(entry)
    return dict(entries[_int(reward["order_list_num"]) - 1])


def user_reward(world: World, uid: int, boss_id: int, order: int,
                modulus: float = GROUP_DEFAULT_REWARD_MODULUS) -> dict[str, Any]:
    """``getUserReward``: what place ``order`` is worth to the character (items not shown)."""
    entry = _reward_row(world, boss_id, order)
    level = user.master_level(world, uid)
    return {"belly": int(_int(entry["belly"]) * level * modulus), "prestige": int(_int(entry["prestige"]) * modulus),
            "experience": int(_int(entry["experience"]) * level * modulus), "gold": _int(entry["gold"]), "items": []}


def _pay(world: World, uid: int, boss_id: int, order: int,
         modulus: float = GROUP_DEFAULT_REWARD_MODULUS) -> dict[str, Any]:
    """``rewardUser``: the reward for place ``order``; the drop's items are created for the notice mail."""
    from . import bag

    reward = user_reward(world, uid, boss_id, order, modulus)
    for column, key in (("belly_num", "belly"), ("prestige_num", "prestige"), ("experience_num", "experience"),
                        ("gold_num", "gold")):
        if reward[key]:
            user.add_resource(world, uid, column, reward[key])
    drop_id = _int(_reward_row(world, boss_id, order)["drop_template_id"])
    if drop_id:
        reward["items"] = bag.drop_items(world, drop_id)
        chat_template.items_gained(world, uid, reward["items"])  # sendCommonItem
    return reward


def _chat_reward(world: World, reward: dict[str, Any]) -> dict[str, Any]:
    """``Boss::makeMessage``: the reward's non-zero parts, items as their info."""
    out: dict[str, Any] = {k: reward[k] for k in ("belly", "prestige", "experience", "gold") if reward.get(k)}
    if reward.get("items"):
        rows = item.get_many(world, reward["items"])
        out["items"] = [item.info(world, r) if item.stackable(world, int(r["item_template_id"])) <= 1 else
                        {"item_id": item.NO_ITEM, "item_template_id": int(r["item_template_id"]),
                         "item_num": int(r["item_num"])} for r in rows.values()]
    return out


def _percent(attack_hp: int, boss_max_hp: int) -> str:
    """``getBossAttackHPPrecent``: one decimal, cut."""
    value = int(attack_hp / boss_max_hp * 1000) / 10
    return f"{value:g}%"


def _mail(world: World, uid: int, template_id: int, data: list[Any], reward: dict[str, Any]) -> None:
    from . import item, mail

    for item_id in reward["items"]:
        row = item.get(world, item_id)
        if row is None:
            continue
        data.append({"item_template_id": int(row["item_template_id"]), "item_number": int(row["item_num"])})
    if reward["items"]:
        mail.send_items(world, uid, reward["items"], template_id, data)
    else:
        mail.send_system(world, uid, template_id, data)


def _reward_round(world: World, boss_id: int, level: int, start: int, end: int, killer: int | None = None) -> None:
    """``Boss::reward``: the killer's reward, then each attacker's by damage place."""
    if killer is not None:
        reward = _pay(world, killer, boss_id, 0)
        _mail(world, killer, MAIL_KILL, [{"boss_id": boss_id}, reward["belly"], reward["prestige"],
                                         reward["experience"], reward["gold"]], reward)
        chat_template.boss_kill(world, killer, boss_id, _chat_reward(world, reward))
    groups = attack_group(world, boss_id, start, end)
    boss_max_hp = max_hp(world, boss_id, level)
    top: list[tuple[int, str, Any]] = []
    for order, (uid, attack_hp) in enumerate(attack_list(world, boss_id, start, end), 1):
        group_id = _int(user.get_fields(world, uid, ["group_id"])["group_id"])
        reward = _pay(world, uid, boss_id, order, _group_modulus(groups, group_id))
        if order <= 3:
            top.append((uid, _percent(attack_hp, boss_max_hp), _chat_reward(world, reward)))
            data = [{"boss_id": boss_id}, reward["belly"], reward["prestige"], reward["experience"], reward["gold"]]
            _mail(world, uid, (MAIL_FIRST, MAIL_SECOND, MAIL_THIRD)[order - 1], data, reward)
            if order == 1:
                from . import achievements

                achievements.notify(world, uid, achievements.WORLD_BOSS_NO1, 1)
        else:
            data = [{"boss_id": boss_id}, attack_hp, _percent(attack_hp, boss_max_hp), order, reward["belly"],
                    reward["prestige"], reward["experience"], reward["gold"]]
            _mail(world, uid, MAIL_OTHER, data, reward)
    for order, (uid, _percent_hp, _reward) in enumerate(top, 1):
        chat_template.boss_attack_place(world, uid, boss_id, order)
    chat_template.boss_attack_hp(world, boss_id, top)


# -- the character's attack row ----------------------------------------------------------------------------------------
def attack_info(world: World, boss_id: int, uid: int) -> dict[str, int]:
    """``getUserBossAttackInfo``: the character's row for this round (cleared when it is from an earlier one)."""
    where = [("uid", "=", uid), ("boss_id", "=", boss_id)]
    row = world.database.select_one(ATTACK_TABLE, _ATTACK_FIELDS, where)
    start = window(world, boss_id)[0]
    if row is not None:
        info = {k: _int(row[k]) for k in _ATTACK_FIELDS}
        if not any(0 < info[k] < start for k in ("last_attack_time", "last_inspire_time")):
            return info
    fields = user.get_fields(world, uid, ["uname", "group_id"])
    info = dict.fromkeys(_ATTACK_FIELDS, 0)
    values = {**info, "uname": fields["uname"], "group_id": _int(fields["group_id"])}
    if row is None:
        world.database.insert(ATTACK_TABLE, {"uid": uid, "boss_id": boss_id, **values})
    else:
        world.database.update(ATTACK_TABLE, values, where)
    return info


def _save(world: World, boss_id: int, uid: int, **values: int) -> None:
    world.database.update(ATTACK_TABLE, values, [("uid", "=", uid), ("boss_id", "=", boss_id)])


def _can_attack(info: dict[str, int], now: int) -> bool:
    """``isAttack``"""
    wait = FREEZE_TIME - (SUB_CDTIME if info["flags"] & FLAGS_SUB_CD_TIME else 0)
    return info["last_attack_time"] + wait <= now


# -- pushes ------------------------------------------------------------------------------------------------------------
def _scene(world: World, boss_id: int) -> list[Session]:
    return [p.session for p in world.towns.get(boss_id, {}).values()]


def _to_scene(session: Session, boss_id: int, name: str, payload: Any) -> None:
    """``sendFilterMessage('town', boss_id, ...)``"""
    for target in _scene(session.world, boss_id):
        city._send(session, target, name, payload)


def _to_all(session: Session, name: str, payload: Any) -> None:
    for target in list(session.world.sessions):
        if target.uid is not None:
            city._send(session, target, name, payload)


# -- the fight ---------------------------------------------------------------------------------------------------------
def _per_attack(world: World, boss_id: int, uid: int, level: int, cost_hp: int) -> dict[str, int]:
    """``attackCallback``: the pay of one attack."""
    config = _config(world, boss_id)
    master = user.master_level(world, uid)
    prestige = int(cost_hp / max_hp(world, boss_id, level) * PRE_ATTACK_PRESTIGE_MODULUS)
    return {"belly": _int(config["belly_basic"]) * master, "experience": _int(config["experience_basic"]) * master,
            "prestige": min(PRE_ATTACK_MAX_PRESTIGE, max(PRE_ATTACK_MIN_PRESTIGE, prestige))}


def _fight(world: World, boss_id: int, uid: int, inspire: int, level: int, hp: int,
           pay: bool = True) -> dict[str, Any]:
    fields = user.get_fields(world, uid, ["uname", "cur_formation"])
    heroes = creature.formation_info(list(user_formation(world, uid)))
    for info in heroes.values():
        for key in ("physicalAttackRatio", "magicAttackRatio", "killAttackRatio"):
            info[key] = info.get(key, 0) + inspire * INSPIRE_INC_RATIO
    army_id, army, team_id = _army(world, boss_id)
    enemy = creature.formation_info(_formation(world, boss_id, level))
    for info in enemy.values():
        info["currHp"] = hp

    def callback(server: dict[str, Any]) -> dict[str, int]:
        if not pay:
            return {}
        got = _per_attack(world, boss_id, uid, level, _int(server["team2"][0]["costHp"]))
        for column, key in (("belly_num", "belly"), ("experience_num", "experience"), ("prestige_num", "prestige")):
            user.add_resource(world, uid, column, got[key])
        return got

    return battle.do_hero(
        world,
        {"uid": uid, "name": fields["uname"], "level": user.master_level(world, uid), "flag": 0,
         "formation": _int(fields["cur_formation"]), "isPlayer": True, "arrHero": heroes},
        {"uid": army_id, "name": army["name"], "level": level, "flag": 0,
         "formation": _int(world.table("TEAM")[team_id]["fid"]), "isPlayer": False, "arrHero": enemy},
        battle.ROUND_NORMAL, callback, {"attackRound": BATTLE_ROUND},
        {"bgid": _int(army["background_id"]), "musicId": army["music_path"], "type": BATTLE_TYPE_BOSS})


def _attack(session: Session, boss_id: int, info: dict[str, int], revive: bool = False) -> dict[str, Any]:
    """``Boss::__attack``"""
    from . import achievements

    world, uid = session.world, _uid(session)
    start, end = window(world, boss_id)
    state = boss(world, boss_id)
    if state["hp"] <= 0:
        return {"success": False}
    level = state["level"]
    result = _fight(world, boss_id, uid, info["inspire"], level, state["hp"])
    cost = _int(result["server"]["team2"][0]["costHp"])
    boss_hp = max(0, state["hp"] - cost)
    world.database.update(BOSS_TABLE, {"hp": boss_hp}, [("boss_id", "=", boss_id)])
    now = int(time.time())
    info["attack_hp"] += cost
    values = {"last_attack_time": now, "attack_hp": info["attack_hp"], "flags": 0}
    if revive:
        values["revive"] = info["revive"] + 1
    _save(world, boss_id, uid, **values)
    achievements.notify(world, uid, achievements.ATTACK_WORLD_BOSS_TIMES, 1)
    if boss_hp <= 0:
        achievements.notify(world, uid, achievements.KILL_WORLD_BOSS, boss_id)
        _to_all(session, PUSH_KILL, [boss_id])
        session.values[SESSION_KILLER + str(boss_id)] = 1
        _set_paid(world, boss_id, start)
        _reward_round(world, boss_id, level, start, end, killer=uid)
        reward_bots(world, boss_id, level, start, end, now)
    ret: dict[str, Any] = {
        "attack_list": attack_top(world, boss_id, start, end, BOSS_ATTACK_LIST_MAX_NUM),
        "attack_group": attack_group(world, boss_id, start, end), "hp": boss_hp}
    if boss_hp <= 0 or random.randint(0, BOSS_SEND_MAX_PROBABILITY) < BOSS_SEND_PROBABILITY:
        _to_scene(session, boss_id, PUSH_UPDATE, dict(ret))
    city.transport(session, *city.birth_coordinate(world, boss_id))  # back to the scene's entrance
    fields = user.get_fields(world, uid, ["belly_num", "prestige_num", "experience_num"])
    ret.update(success=True, last_attack_time=now, attack_hp=info["attack_hp"], fight_ret=result["client"],
               belly=_int(fields["belly_num"]), prestige=_int(fields["prestige_num"]),
               experience=_int(fields["experience_num"]))
    return ret


# -- RPC methods -------------------------------------------------------------------------------------------------------
def _scene_boss(session: Session, boss_id: Any = None) -> int:
    """The boss whose scene the character is in (``revive``/``attack``/``subCdTime``: must be ``boss_id``); 0 if
    none."""
    town = city.current_town(session)
    if boss_id is not None and int(boss_id) != town:
        return 0
    return town if is_boss_town(session.world, town) else 0


@rpc("boss.getBossOffset")
def get_boss_offset(session: Session) -> int:
    """``GameConf::BOSS_OFFSET`` (0 for every server)."""
    return BOSS_OFFSET


@rpc("boss.canEnter")
def can_enter(session: Session, boss_id: Any) -> bool:
    world, boss_id = session.world, int(boss_id)
    if not is_boss_town(world, boss_id):
        raise RpcError("fake", f"invalid boss id {boss_id}")
    return is_boss_time(world, boss_id) and boss(world, boss_id)["hp"] > 0


@rpc("boss.enterBossCopy")
def enter_boss_copy(session: Session, boss_id: Any, x: Any, y: Any) -> dict[str, Any] | list[Any]:
    """``Boss::enterBossCopy``: into the boss's scene; the scene's people get ``boss.updateUserCount``."""
    from . import switch

    world, uid = session.world, _uid(session)
    boss_id, x, y = int(boss_id), int(x), int(y)
    if not switch.is_open(world, uid, SWITCH_ACTIVE):
        raise RpcError("fake", "activities not open")
    if not is_boss_town(world, boss_id):
        raise RpcError("fake", f"invalid boss id {boss_id}")
    if not is_boss_time(world, boss_id):
        return []
    state = boss(world, boss_id)
    if state["hp"] <= 0:
        return []
    info = attack_info(world, boss_id, uid)
    if info["flags"] & FLAGS_BOT:
        return []
    if city.current_town(session):
        raise RpcError("fake", "already in a town")
    if not city.is_valid_coordinate(world, boss_id, x, y):
        x, y = city.birth_coordinate(world, boss_id)
    city._join(session, boss_id, x, y)
    count = len(world.towns.get(boss_id, {}))
    _to_scene(session, boss_id, PUSH_USER_COUNT, [count])
    start, end = window(world, boss_id)
    return {"attack_list": attack_top(world, boss_id, start, end, BOSS_ATTACK_LIST_MAX_NUM),
            "attack_group": attack_group(world, boss_id, start, end), "hp": state["hp"],
            "max_hp": max_hp(world, boss_id, state["level"]), "level": state["level"], "user_count": count,
            "attack_hp": info["attack_hp"], "inspire": info["inspire"], "revive": info["revive"],
            "last_attack_time": info["last_attack_time"], "flags": info["flags"]}


@rpc("boss.leaveBossCopy")
def leave_boss_copy(session: Session) -> None:
    if not _scene_boss(session):
        raise RpcError("fake", "not in a boss scene")
    city.leave(session)


@rpc("boss.inspire")
def inspire(session: Session) -> dict[str, Any] | list[Any]:
    """``Boss::inspire``: costs 10 experience per level; succeeds 80% of the time, 6 points less per inspire."""
    world, uid = session.world, _uid(session)
    boss_id = _scene_boss(session)
    if not boss_id:
        raise RpcError("fake", "not in a boss scene")
    if not is_boss_time(world, boss_id):
        return []
    info = attack_info(world, boss_id, uid)
    if info["flags"] & FLAGS_BOT or info["inspire"] >= MAX_INSPIRE_NUM:
        return []
    if not user.add_resource(world, uid, "experience_num", -INSPIRE_REQ_EXPERIENCE * user.master_level(world, uid)):
        return []
    if random.randint(0, INSPIRE_EXPERIENCE_MAX_RAND) > INSPIRE_EXPERIENCE_RAND - info["inspire"] * \
            INSPIRE_EXPERIENCE_DEC_RAND:
        return {"inspire_success": False}
    _save(world, boss_id, uid, inspire=info["inspire"] + 1, last_inspire_time=int(time.time()))
    return {"inspire_success": True}


@rpc("boss.inspireByGold")
def inspire_by_gold(session: Session) -> bool:
    world, uid = session.world, _uid(session)
    boss_id = _scene_boss(session)
    if not boss_id:
        raise RpcError("fake", "not in a boss scene")
    if not is_boss_time(world, boss_id):
        return False
    info = attack_info(world, boss_id, uid)
    if info["flags"] & FLAGS_BOT or info["inspire"] >= MAX_INSPIRE_NUM:
        return False
    if not user.add_resource(world, uid, "gold_num", -INSPIRE_REQ_GOLD):
        return False
    _save(world, boss_id, uid, inspire=info["inspire"] + 1, last_inspire_time=int(time.time()))
    return True


@rpc("boss.revive")
def revive(session: Session, boss_id: Any) -> dict[str, Any] | list[Any]:
    """``Boss::revive``: VIP 6; 5 gold, 5 more each time; attacks at once."""
    world, uid = session.world, _uid(session)
    boss_id = _scene_boss(session, boss_id)
    if not boss_id or not is_boss_time(world, boss_id):
        return []
    info = attack_info(world, boss_id, uid)
    if info["flags"] & FLAGS_BOT:
        return []
    if _int(user.get_fields(world, uid, ["vip"])["vip"]) < REVIVE_REQ_VIP_LEVEL:
        return []
    with world.database.transaction():
        if not user.add_resource(world, uid, "gold_num", -(REVIVE_REQ_GOLD + info["revive"] * REVIVE_REQ_INC_GOLD)):
            return []
        return _attack(session, boss_id, info, revive=True)


@rpc("boss.attack")
def attack(session: Session, boss_id: Any) -> dict[str, Any] | list[Any]:
    world, uid = session.world, _uid(session)
    boss_id = _scene_boss(session, boss_id)
    if not boss_id or not is_boss_time(world, boss_id):
        return []
    info = attack_info(world, boss_id, uid)
    if info["flags"] & FLAGS_BOT or not _can_attack(info, int(time.time())):
        return []
    with world.database.transaction():
        return _attack(session, boss_id, info)


@rpc("boss.subCdTime")
def sub_cd_time(session: Session, boss_id: Any) -> bool:
    """``Boss::subCdTime``: 10 gold for 30 s off the wait of this attack."""
    world, uid = session.world, _uid(session)
    boss_id = _scene_boss(session, boss_id)
    if not boss_id or not is_boss_time(world, boss_id):
        return False
    info = attack_info(world, boss_id, uid)
    if info["flags"] & (FLAGS_BOT | FLAGS_SUB_CD_TIME) or _can_attack(info, int(time.time())):
        return False
    if not user.add_resource(world, uid, "gold_num", -SUB_CDTIME_REQ_GOLD):
        return False
    _save(world, boss_id, uid, flags=info["flags"] | FLAGS_SUB_CD_TIME)
    return True


@rpc("boss.over")
def over(session: Session) -> dict[str, Any]:
    """``Boss::over``: the character's result once the boss is dead or its time is up (``is_expired`` before)."""
    world, uid = session.world, _uid(session)
    boss_id = _scene_boss(session)
    if not boss_id:
        raise RpcError("fake", "not in a boss scene")
    state = boss(world, boss_id)
    start = state["start_time"]
    end = window(world, boss_id, start)[1] if start else 0
    if time.time() < end and state["hp"] != 0:
        return {"is_expired": True}
    killer = bool(session.values.get(SESSION_KILLER + str(boss_id)))
    ret: dict[str, Any] = {"is_expired": False, "boss_id": boss_id, "is_killed": killer,
                           "max_hp": max_hp(world, boss_id, state["level"]), "attack_hp": 0, "order": 0, "reward": []}
    for order, (attacker, attack_hp) in enumerate(attack_list(world, boss_id, start, end), 1):
        if attacker == uid:
            group_id = _int(user.get_fields(world, uid, ["group_id"])["group_id"])
            modulus = _group_modulus(attack_group(world, boss_id, start, end), group_id)
            ret.update(attack_hp=attack_hp, order=order, reward=user_reward(world, uid, boss_id, order, modulus))
            break
    if killer:
        ret["killer_reward"] = user_reward(world, uid, boss_id, 0)
        session.values.pop(SESSION_KILLER + str(boss_id), None)
    return ret


# -- the boss bot ------------------------------------------------------------------------------------------------------
def before_end(world: World, boss_id: int, now: float | None = None) -> int:
    """``getBeforeBossEndTime``: the end of the last window ended by ``now`` (0 if none in the last 8 days)."""
    now = int(time.time() if now is None else now)
    at, last = now - 8 * DAY, 0
    for _ in range(64):
        start, end = window(world, boss_id, at)
        if not start or end > now:
            break
        last, at = end, end
    return last


def _setting_status(world: World, boss_id: int, now: int) -> int:
    """``getBossBot``'s ``set_status``: 1 the bot can be set, 2 not now, 3 the hour after a round."""
    prev_end, next_start = before_end(world, boss_id, now), window(world, boss_id, now)[0]
    if prev_end <= now < prev_end + BOT_SET_TIME_SUFFIX:
        return 3
    if now < prev_end + BOT_SET_TIME_SUFFIX or now > next_start - BOT_SET_TIME_PRE:
        return 2
    return 1


def reward_bots(world: World, boss_id: int, level: int, start: int, end: int, kill_time: int) -> None:
    """``rewardForBotList``: each bot set for the round (its row's last attack is the round's start)."""
    rows = world.database.select(ATTACK_TABLE, ["uid", "flags"], [("boss_id", "=", boss_id),
                                                                  ("last_attack_time", "=", start)])
    for row in rows:
        if _int(row["flags"]) & FLAGS_BOT:
            _reward_bot(world, _int(row["uid"]), boss_id, level, start, end, kill_time, _int(row["flags"]))


def _reward_bot(world: World, uid: int, boss_id: int, level: int, start: int, end: int, kill_time: int,
                flags: int) -> None:
    """``rewardForBot``"""
    boss_max_hp = max_hp(world, boss_id, level)
    once = sum(_int(_fight(world, boss_id, uid, 0, level, boss_max_hp, pay=False)["server"]["team2"][0]["costHp"])
               for _ in range(2)) / 2
    duration = min(kill_time, end) - start
    sub_times = sub_gold = 0
    if flags & FLAGS_BOT_SUB_CD_TIME:
        gold = _int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
        sub_times = min(gold // SUB_CDTIME_REQ_GOLD, duration // BOT_SUB_ATTACK_TIME)
        sub_gold = sub_times * SUB_CDTIME_REQ_GOLD
        if sub_gold:
            user.add_resource(world, uid, "gold_num", -sub_gold)
    times = (duration - sub_times * BOT_SUB_ATTACK_TIME) // BOT_ATTACK_TIME + sub_times
    total = int(times * once)
    order = BOT_ORDER_EXCURSION + sum(1 for _u, hp in attack_list(world, boss_id, start, end) if total < hp)
    per = _per_attack(world, boss_id, uid, level, int(once))
    got = {k: v * times for k, v in per.items()}
    for column, key in (("belly_num", "belly"), ("experience_num", "experience"), ("prestige_num", "prestige")):
        if got[key]:
            user.add_resource(world, uid, column, got[key])
    group_id = _int(user.get_fields(world, uid, ["group_id"])["group_id"])
    reward = _pay(world, uid, boss_id, order, _group_modulus(attack_group(world, boss_id, start, end), group_id))
    data: list[Any] = [{"boss_id": boss_id}, total, _percent(total, boss_max_hp), got["experience"],
                       got["prestige"], order, reward["belly"], reward["prestige"], reward["experience"]]
    if flags & FLAGS_BOT_SUB_CD_TIME:
        data += [sub_times, sub_gold]
    _mail(world, uid, MAIL_BOT_SUB_TIME if flags & FLAGS_BOT_SUB_CD_TIME else MAIL_BOT, data, reward)
    target = world.session_of(uid)
    if target is not None:
        fields = user.get_fields(world, uid, ["gold_num", "belly_num", "experience_num", "prestige_num"])
        city._send(target, target, "re.user.updateUser", {k: _int(v) for k, v in fields.items()})


_timer: dict[int, asyncio.TimerHandle] = {}


def run_due(world: World, now: float | None = None) -> None:
    """🧪 The boss timers that are due (rpcfw's ``bossComing``, ``bossStart``, ``rewardForTimer`` / ``bossEnd``),
    then a timer for the next one. Run at login and by that timer."""
    now = int(time.time() if now is None else now)
    upcoming: list[int] = []
    for boss_id in world.table("BOSS"):
        boss_id = int(boss_id)
        if not is_boss_town(world, boss_id):
            continue
        state = boss(world, boss_id, now)
        start, end = window(world, boss_id, now)
        if not start:
            continue
        for at, job in ((start - BOSS_COMING_TIME, "coming"), (start, "start")):
            if at <= now < end and _once(world, f"boss.{job}.{boss_id}.{start}"):
                (chat_template.boss_being_start if job == "coming" else chat_template.boss_start)(world, boss_id)
        upcoming += [at for at in (start - BOSS_COMING_TIME, start, end, end + BOSS_END_TIME_SHIFT) if at > now]
        if state["start_time"] and state["start_time"] < start:  # the last round's end
            last_end = window(world, boss_id, state["start_time"])[1]
            upcoming += [at for at in (last_end, last_end + BOSS_END_TIME_SHIFT) if at > now]
    _schedule(world, now, min(upcoming) if upcoming else now + 3600)


def _once(world: World, key: str) -> bool:
    """Mark a job done (``t_emu_meta``); False when it already was."""
    conn = world.database.conn
    if conn.execute("SELECT 1 FROM t_emu_meta WHERE key = ?", (key,)).fetchone():
        return False
    conn.execute("INSERT INTO t_emu_meta (key, value) VALUES (?, ?)", (key, str(int(time.time()))))
    return True


def _schedule(world: World, now: int, at: int) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    old = _timer.pop(id(world), None)
    if old is not None:
        old.cancel()
    _timer[id(world)] = loop.call_later(max(1, at - now + 1), _on_timer, world)


def _on_timer(world: World) -> None:
    _timer.pop(id(world), None)
    try:
        with world.database.transaction():
            run_due(world)
    except Exception:  # noqa: BLE001 - a timer must not take the loop down; the job runs on the next call
        logging.getLogger(__name__).exception("boss timer failed")


@rpc("boss.getBossBot")
def get_boss_bot(session: Session, boss_id: Any) -> dict[str, Any]:
    """Whether the bot can be set now and whether it is (``bot``, ``bot_sub_cdtime``)."""
    world, uid, boss_id = session.world, _uid(session), _int(boss_id)
    if is_boss_town(world, boss_id):
        boss(world, boss_id)  # the last round's bots are paid before the row is cleared
    status = _setting_status(world, boss_id, int(time.time()))
    if status == 3:
        return {"set_status": 3}
    flags = attack_info(world, boss_id, uid)["flags"]
    return {"set_status": status, "bot": bool(flags & FLAGS_BOT), "bot_sub_cdtime": bool(flags & FLAGS_BOT_SUB_CD_TIME)}


@rpc("boss.setBossBot")
def set_boss_bot(session: Session, boss_id: Any, sub_cd: Any = 0) -> bool:
    world, uid, boss_id = session.world, _uid(session), _int(boss_id)
    if is_boss_town(world, boss_id):
        boss(world, boss_id)  # the last round's bots are paid before the row is cleared
    if not is_boss_town(world, boss_id) or _setting_status(world, boss_id, int(time.time())) != 1:
        return False
    flags = attack_info(world, boss_id, uid)["flags"]
    if flags & FLAGS_BOT:
        return False
    vip = _int(user.get_fields(world, uid, ["vip"])["vip"])
    if not _int(world.table("VIP")[vip]["boss_atk_gold"]):
        return False
    flags |= FLAGS_BOT | (FLAGS_BOT_SUB_CD_TIME if _int(sub_cd) else 0)
    _save(world, boss_id, uid, flags=flags, last_attack_time=window(world, boss_id)[0])
    return True


@rpc("boss.unsetBossBot")
def unset_boss_bot(session: Session, boss_id: Any) -> bool:
    world, uid, boss_id = session.world, _uid(session), _int(boss_id)
    if is_boss_town(world, boss_id):
        boss(world, boss_id)  # the last round's bots are paid before the row is cleared
    if not is_boss_town(world, boss_id) or _setting_status(world, boss_id, int(time.time())) != 1:
        return False
    flags = attack_info(world, boss_id, uid)["flags"]
    if not flags & FLAGS_BOT:
        return False
    _save(world, boss_id, uid, flags=flags & ~(FLAGS_BOT | FLAGS_BOT_SUB_CD_TIME),
          last_attack_time=before_end(world, boss_id))
    return True
