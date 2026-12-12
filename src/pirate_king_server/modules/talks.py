"""Talks (``rpcfw/module/talks``, "会谈"): chatting with NPCs for rewards or new heroes.

* The character has talk windows (one, a second at level 40, a third at 60), each showing an event from
  ``TALKS_EVENT``. Starting a talk (``startTalks``) gives the event's rewards (belly and experience times the level,
  gold, prestige, an item) or, for a hero event, the hero (once its army is beaten), then draws a new event.
* Talks a day: 4 to level 39, 5 to 59, 6 after; unused ones are saved up to ``TOP_LIMIT`` 3 (30) in all.
* A window can be redrawn for 10 gold (``VIP.talks_refresh_times`` a day), or all at once with VIP ``talks_refresh``;
  ``openFreeMode`` (VIP ``talks_free_mode`` gold) makes redrawing free for good. A hero event comes up 3 % of the time.
* A talk counts for the quests that ask for one (``TaskOperateType::CHAT``).

New heroes are announced; talks count for activity and festival points.
"""

from __future__ import annotations

import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import days_between, is_same_day
from ..world import World
from . import active, bag, copy, hero, item, switch, task, user

TABLE = "t_talks"
FIELDS = ["uid", "talk_times", "talk_accumulate", "talk_date", "refresh_times", "refresh_date", "open_free_mode",
          "va_talks_info"]
SWITCH_NPC_CHAT = 13
OPERATE_CHAT = 26
TOP_LIMIT_TALKS = 3
# TalksConf
WIN_OPEN_LVS = (40, 60)
MAX_TALK_TIMES = ((999, 6), (59, 5), (39, 4))
REFRESH_GOLD = 10
REFRESH_TIME = 14400
HERO_TYPE, NORMAL_TYPE = 2, 1
FREE_MODE = 1
HERO_WEIGHT = 300
LITTLE_WHITE_PERCENT = 10000


def _uid(session: Session) -> int:
    assert session.uid is not None
    if not switch.is_open(session.world, session.uid, SWITCH_NPC_CHAT):
        raise RpcError("fake", "talks are not open")
    return session.uid


def talks_a_day(level: int) -> int:
    """``__getUserTalksTimesPerDay``"""
    num = 0
    for lv, times in MAX_TALK_TIMES:
        if level > lv:
            break
        num = times
    return num


def _roll() -> int:
    return random.randint(0, LITTLE_WHITE_PERCENT)


def _events(world: World, info: dict[str, Any], level: int) -> list[dict[str, Any]]:
    """``getRandEvent``: the events that may come up (a hero event 3 % of the time, while heroes are left)."""
    kind = HERO_TYPE if _roll() < HERO_WEIGHT else NORMAL_TYPE
    chosen: list[dict[str, Any]] = []
    normal: list[dict[str, Any]] = []
    out = info["va_talks_info"]["out_heros"]
    for event in world.table("TALKS_EVENT").values():
        if int(event["open_lv"]) > level:
            continue
        if int(event["type"]) == kind:
            hero_ready = kind == HERO_TYPE and int(event["hero_id"]) not in out \
                and copy.is_enemy_defeated(world, info["uid"], int(event["army_id"])) != 0
            if hero_ready or int(event["army_id"]) == 0:
                chosen.append(dict(event))
        if int(event["type"]) == NORMAL_TYPE:
            normal.append(dict(event))
    return chosen or normal


def _draw(world: World, info: dict[str, Any], level: int) -> int:
    """``getOnlyEvent``: a hero event already in a window is drawn again."""
    events = _events(world, info, level)
    for _ in range(49):
        if not events:
            events = [dict(e) for e in world.table("TALKS_EVENT").values()
                      if int(e["open_lv"]) <= level and int(e["type"]) == NORMAL_TYPE]
        pick = item.weighted_sample(dict(enumerate(events)), 1, replace=False)[0]
        event = events[pick]
        if int(event["type"]) == HERO_TYPE and int(event["id"]) in info["va_talks_info"]["talk_win"].values():
            del events[pick]
            continue
        return int(event["id"])
    return int(events[pick]["id"])


def _save(world: World, info: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: info[k] for k in FIELDS[1:]}, [("uid", "=", info["uid"])])


def load(world: World, uid: int, now: int | None = None) -> dict[str, Any]:
    """``getUserTalksInfo``: the row (made with one window), with the day's talks and redraws reset."""
    now = int(time.time()) if now is None else now
    level = user.master_level(world, uid)
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid), ("status", "!=", 0)])
    if row is None:
        info: dict[str, Any] = {"uid": uid, "talk_times": 0, "talk_accumulate": 0, "talk_date": now,
                                "refresh_times": 0, "refresh_date": 0, "open_free_mode": 0,
                                "va_talks_info": {"talk_win": {}, "out_heros": []}}
        info["va_talks_info"]["talk_win"][1] = _draw(world, info, level)
        world.database.insert(TABLE, {**info, "status": 1})
        row = info
    info = {k: int(v) for k, v in row.items() if k != "va_talks_info"}
    va = dict(row["va_talks_info"] or {})
    info["va_talks_info"] = {"talk_win": {int(k): int(v) for k, v in dict(va.get("talk_win") or {}).items()},
                             "out_heros": [int(h) for h in (va.get("out_heros") or [])]}
    changed = False
    if not is_same_day(info["refresh_date"], REFRESH_TIME, now):
        info.update(refresh_date=now, refresh_times=0)
        changed = True
    if not is_same_day(info["talk_date"], REFRESH_TIME, now):
        num = talks_a_day(level)
        days = days_between(info["talk_date"], REFRESH_TIME, now) - 1
        saved = info["talk_accumulate"] + num - info["talk_times"] + days * num
        info.update(talk_date=now, talk_times=0,
                    talk_accumulate=min(saved, int(world.table("TOP_LIMIT")[TOP_LIMIT_TALKS]) - num))
        changed = True
    if changed:
        _save(world, info)
    return info


def open_window(world: World, uid: int, level: int) -> int | None:
    """``EnTalks::openTalksWindow``, at each level-up of the main character: a new window at levels 40 and 60."""
    if not switch.is_open(world, uid, SWITCH_NPC_CHAT):
        return None
    info = load(world, uid)
    windows = len(info["va_talks_info"]["talk_win"])
    if sum(1 for lv in WIN_OPEN_LVS if level >= lv) <= windows - 1:
        return None
    event_id = _draw(world, info, level)
    info["va_talks_info"]["talk_win"][windows + 1] = event_id
    _save(world, info)
    return event_id


@rpc("talks.getUserTalksInfo")
def get_user_talks_info(session: Session) -> dict[str, Any]:
    return load(session.world, _uid(session))


@rpc("talks.startTalks")
def start_talks(session: Session, win_id: Any) -> dict[str, Any]:
    world, uid, win_id = session.world, _uid(session), int(win_id)
    level = user.master_level(world, uid)
    num = talks_a_day(level)
    info = load(world, uid)
    if info["talk_times"] >= num and info["talk_accumulate"] <= 0:
        raise RpcError("fake", "no talks left today")
    event_id = info["va_talks_info"]["talk_win"].get(win_id)
    if not event_id:
        raise RpcError("fake", f"no talk window {win_id}")
    event = world.table("TALKS_EVENT")[event_id]
    bag_info: Any = []
    if int(event["type"]) == HERO_TYPE:
        htid = int(event["hero_id"])
        if not world.database.count("t_hero", [("uid", "=", uid), ("htid", "=", htid)]):
            hero.add_new_hero_to_pub(world, uid, htid)
            from . import chat_template

            chat_template.tagged(world, uid, chat_template.MSG_TALK_HERO, "htid", htid, channel="world")
        info["va_talks_info"]["out_heros"].append(htid)
    else:
        user.add_resource(world, uid, "belly_num", int(event["belly"]) * level)
        user.add_resource(world, uid, "gold_num", int(event["gold"]))
        user.add_resource(world, uid, "experience_num", int(event["experience"]) * level)
        user.add_resource(world, uid, "prestige_num", int(event["prestige"]))
        if int(event["item_id"]) and int(event["item_num"]):
            the_bag = bag.Bag(world, uid)
            the_bag.add_items(item.add(world, int(event["item_id"]), int(event["item_num"]), uid), True)
            bag_info = the_bag.update()
    new_id = _draw(world, info, level)
    info["va_talks_info"]["talk_win"][win_id] = new_id
    if info["talk_times"] < num:
        info["talk_times"] += 1
    else:
        info["talk_accumulate"] -= 1
    info["talk_date"] = int(time.time())
    _save(world, info)
    task.notify_operate(world, uid, OPERATE_CHAT)
    active.add_times(world, uid, active.TALKS)
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_TALKS)
    return {"id": new_id, "bagInfo": bag_info}


def _refresh_limit(world: World, uid: int) -> int:
    return int(world.table("VIP")[int(user.get_fields(world, uid, ["vip"])["vip"])]["talks_refresh_times"])


@rpc("talks.refresh")
def refresh(session: Session, win_id: Any) -> int:
    """Redraw one window: 10 gold unless free mode is on."""
    world, uid, win_id = session.world, _uid(session), int(win_id)
    info = load(world, uid)
    free = info["open_free_mode"] == FREE_MODE
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    if not free and gold < REFRESH_GOLD:
        raise RpcError("fake", "not enough gold")
    if not 0 < win_id <= len(info["va_talks_info"]["talk_win"]):
        raise RpcError("fake", f"no talk window {win_id}")
    limit = _refresh_limit(world, uid)
    if not free and limit != 0 and info["refresh_times"] >= limit:
        raise RpcError("fake", "no redraws left today")
    event_id = _draw(world, info, user.master_level(world, uid))
    info["va_talks_info"]["talk_win"][win_id] = event_id
    info["refresh_times"] += 1
    info["refresh_date"] = int(time.time())
    _save(world, info)
    if not free:
        user.add_resource(world, uid, "gold_num", -REFRESH_GOLD)
    return event_id


@rpc("talks.refreshAll")
def refresh_all(session: Session) -> dict[int, int]:
    world, uid = session.world, _uid(session)
    vip = world.table("VIP")[int(user.get_fields(world, uid, ["vip"])["vip"])]
    if not vip["talks_refresh"]:
        raise RpcError("fake", "redrawing all needs a higher VIP level")
    info = load(world, uid)
    windows = len(info["va_talks_info"]["talk_win"])
    free = info["open_free_mode"] == FREE_MODE
    if not free and int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) < REFRESH_GOLD * windows:
        raise RpcError("fake", "not enough gold")
    limit = int(vip["talks_refresh_times"])
    if not free and limit != 0 and info["refresh_times"] + windows > limit:
        raise RpcError("fake", "no redraws left today")
    level = user.master_level(world, uid)
    result = {}
    for win in range(1, windows + 1):
        result[win] = info["va_talks_info"]["talk_win"][win] = _draw(world, info, level)
    info["refresh_times"] += windows
    info["refresh_date"] = int(time.time())
    _save(world, info)
    if not free:
        user.add_resource(world, uid, "gold_num", -REFRESH_GOLD * windows)
    return result


@rpc("talks.getHeroList")
def get_hero_list(session: Session) -> list[int]:
    """The heroes talks can still bring (their army beaten, not met yet)."""
    world, uid = session.world, _uid(session)
    level = user.master_level(world, uid)
    out = load(world, uid)["va_talks_info"]["out_heros"]
    return [int(e["hero_id"]) for e in world.table("TALKS_EVENT").values()
            if int(e["open_lv"]) <= level and int(e["type"]) == HERO_TYPE
            and copy.is_enemy_defeated(world, uid, int(e["army_id"])) != 0 and int(e["hero_id"]) not in out]


@rpc("talks.openFreeMode")
def open_free_mode(session: Session) -> str:
    world, uid = session.world, _uid(session)
    gold = int(world.table("VIP")[int(user.get_fields(world, uid, ["vip"])["vip"])]["talks_free_mode"] or 0)
    if not gold:
        raise RpcError("fake", "free mode needs a higher VIP level")
    info = load(world, uid)
    if info["open_free_mode"] == FREE_MODE:
        return "ok"
    if not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "not enough gold")
    info["open_free_mode"] = FREE_MODE
    _save(world, info)
    return "ok"
