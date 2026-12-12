"""The mysterious sea (``rpcfw/module/cruise``, ``t_cruise``; switch 53) and gem imprinting (``gemimprint``), which
spends the cruise's carving stones.

A board of 15 nodes (``CRUISE_MAP``) walked with a die: 5 free throws a day, then ``VIP.cruise_num`` gold throws
(40-100 gold). The node where a throw ends pays its reward (belly, experience, gold... and carving stones, reward type
23) and, one time in ten, asks a question (``CRUISE_ANSWER``: each answer pays a reward). Node 6 forks: the walk stops
there until ``chooseNode`` picks the way (0: by chance, 7 one time in five, else 10; or one of them for 100 gold).
``reCruise`` (100 gold) sets the next throw's number. Gem imprinting raises a gem's ``gem_imprint_lv`` for
``gem_imprint_cost[level]`` carving stones (rpcfw gave the level no effect).

🧪 Changed from rpcfw, which had these holes: gold throws stop when the day's are used and need the gold; ``chooseNode``
is only for a walk waiting at the fork, for one of its ways, and a walk of one step is paid there; after it the next
throw rolls again (rpcfw replayed the old number); ``reCruise`` takes 1-6; a question is answered once; imprinting
needs the stones and the player's own gem, up to the cost table's last level."""

from __future__ import annotations

import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import forge, item, reward, switch, user

TABLE = "t_cruise"
FIELDS = ["carved_stone", "free_dice_times", "gold_dice_times", "dice_time", "va_node_info"]
SWITCH_CRUISE = 53
FREE_DICE = 5
DICE_GOLD = [40] * 10 + [45, 50, 55, 60, 65, 70, 75, 80, 85, 90, 95] + [100] * 14
CHOOSE_GOLD = RECRUISE_GOLD = 100
#: ``chooseNode(0)``: (node, weight)
RANDOM_WAYS = [(7, 2000), (10, 8000)]
QUESTIONS, QUESTION_PERCENT = 69, 10


def _vip_dice(world: World, uid: int) -> int:
    return int(world.table("VIP")[int(user.get_fields(world, uid, ["vip"])["vip"])]["cruise_num"])


def load(world: World, uid: int) -> dict[str, Any]:
    """``CruiseLogic::cruiseInfo``: the row (made on first use); the day's throws back at 04:00."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    now = int(time.time())
    if row is None:
        row = {"carved_stone": 0, "free_dice_times": FREE_DICE, "gold_dice_times": _vip_dice(world, uid),
               "dice_time": now, "va_node_info": {"node": 1, "num": 0, "left_cruise": 0}}
        world.database.insert(TABLE, {"uid": uid, **row})
    info: dict[str, Any] = {k: int(row[k]) for k in FIELDS[:-1]}
    info["va_node_info"] = dict(row["va_node_info"] or {})
    if not is_same_day(info["dice_time"], 14400, now):
        info.update(free_dice_times=FREE_DICE, gold_dice_times=_vip_dice(world, uid), dice_time=now)
        save(world, uid, info)
    return info


def save(world: World, uid: int, info: dict[str, Any]) -> None:
    """Everything but the carving stones, which only ``add_carved_stone`` writes (rewards add them mid-walk)."""
    world.database.update(TABLE, {k: info[k] for k in FIELDS[1:]}, [("uid", "=", uid)])


def add_carved_stone(world: World, uid: int, num: int) -> None:
    stones = load(world, uid)["carved_stone"]
    world.database.update(TABLE, {"carved_stone": max(stones + int(num), 0)}, [("uid", "=", uid)])


def _uid(session: Session) -> int:
    if session.uid is None or not switch.is_open(session.world, session.uid, SWITCH_CRUISE):
        raise RpcError("fake", "the cruise is not open")
    return session.uid


def _arrive(world: World, uid: int, info: dict[str, Any], node: int, step: dict[str, Any]) -> None:
    """The walk ends on ``node``: its reward, and maybe a question."""
    rewards = world.table("CRUISE_MAP")[node]["reward"]
    step["reward"] = rewards
    reward.give(world, uid, rewards)
    if random.randint(1, 100) <= QUESTION_PERCENT:
        question = random.randint(1, QUESTIONS)
        step["task"] = {"fortuitousType": 1, "fortuitousId": question}
        info["va_node_info"]["fortuitousId"] = question


def _walk(world: World, uid: int, info: dict[str, Any], start: int,
          steps: int) -> tuple[list[dict[str, Any]], int, int]:
    """Walk ``steps`` nodes from ``start``; stops before a fork. (steps walked, last node, steps left)"""
    board = world.table("CRUISE_MAP")
    node = start
    walked: list[dict[str, Any]] = []
    for i in range(steps):
        nxt = board[node]["nextId"]
        if isinstance(nxt, dict):
            return walked, node, steps - i
        node = int(nxt)
        step: dict[str, Any] = {"node": node}
        walked.append(step)
        if i + 1 == steps:
            _arrive(world, uid, info, node, step)
    return walked, node, 0


def _throw(world: World, uid: int) -> dict[str, Any]:
    info = load(world, uid)
    nodes = info["va_node_info"]
    if nodes.get("left_cruise"):
        raise RpcError("fake", "the walk waits at the fork")
    if info["free_dice_times"] > 0:
        info["free_dice_times"] -= 1
    else:
        if info["gold_dice_times"] <= 0:
            raise RpcError("fake", "no throws left today")
        gold = DICE_GOLD[max(len(DICE_GOLD) - info["gold_dice_times"], 0)]
        if not user.add_resource(world, uid, "gold_num", -gold):
            raise RpcError("fake", "not enough gold")
        info["gold_dice_times"] -= 1
    info["dice_time"] = int(time.time())
    num = int(nodes.get("num") or 0) or random.randint(1, 6)
    nodes["num"] = 0
    walked, node, left = _walk(world, uid, info, int(nodes["node"]), num)
    nodes["node"], nodes["left_cruise"] = node, left
    if left:
        nodes["num"] = num
    save(world, uid, info)
    return {"num": num, "left_cruise": left, "node_info": walked, "node": node}


@rpc("cruise.cruiseInfo")
def cruise_info(session: Session) -> dict[str, Any]:
    info = load(session.world, _uid(session))
    info["node_info"] = info.pop("va_node_info")
    return info


@rpc("cruise.throwDice")
def throw_dice(session: Session) -> dict[str, Any]:
    return _throw(session.world, _uid(session))


@rpc("cruise.chooseNode")
def choose_node(session: Session, map_id: Any) -> dict[str, Any]:
    world, uid, map_id = session.world, _uid(session), int(map_id)
    info = load(world, uid)
    nodes = info["va_node_info"]
    left = int(nodes.get("left_cruise") or 0)
    ways = [int(n) for n in dict(world.table("CRUISE_MAP")[int(nodes["node"])]["nextId"] or {}).values()] \
        if isinstance(world.table("CRUISE_MAP")[int(nodes["node"])]["nextId"], dict) else []
    if left <= 0 or not ways:
        raise RpcError("fake", "the walk is not at a fork")
    if map_id == 0:
        node = random.choices([n for n, _ in RANDOM_WAYS], [w for _, w in RANDOM_WAYS])[0]
    elif map_id in ways:
        if not user.add_resource(world, uid, "gold_num", -CHOOSE_GOLD):
            raise RpcError("fake", "not enough gold")
        node = map_id
    else:
        raise RpcError("fake", f"node {map_id} is not a way from the fork")
    first: dict[str, Any] = {"node": node}
    if left == 1:
        _arrive(world, uid, info, node, first)
    walked, node, _ = _walk(world, uid, info, node, left - 1)
    nodes.update(node=node, left_cruise=0, num=0)
    save(world, uid, info)
    return {"num": left, "node_info": [first, *walked], "left_cruise": 0, "node": node}


@rpc("cruise.reCruise")
def re_cruise(session: Session, num: Any) -> dict[str, Any]:
    world, uid, num = session.world, _uid(session), int(num)
    if not 1 <= num <= 6:
        raise RpcError("fake", f"a die has no {num}")
    if not user.add_resource(world, uid, "gold_num", -RECRUISE_GOLD):
        raise RpcError("fake", "not enough gold")
    info = load(world, uid)
    info["va_node_info"]["num"] = num
    save(world, uid, info)
    return _throw(world, uid)


@rpc("cruise.answer")
def answer(session: Session, node: Any, choice: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    question = int(info["va_node_info"].pop("fortuitousId", 0) or 0)
    answers = world.table("CRUISE_ANSWER").get(question)
    if not answers or int(choice) not in answers:
        raise RpcError("fake", "no question to answer")
    save(world, uid, info)
    got = reward.give(world, uid, [answers[int(choice)]])
    result: dict[str, Any] = {"ret": "ok"}
    if "grid" in got:
        result["bagInfo"] = got["grid"]
    return result


@rpc("gemimprint.materialsInfo")
def materials_info(session: Session) -> dict[str, int]:
    assert session.uid is not None
    return {"carved_stone": load(session.world, session.uid)["carved_stone"]}


@rpc("gemimprint.gemImprint")
def gem_imprint(session: Session, item_id: Any = False) -> None:
    world, uid = session.world, session.uid
    assert uid is not None
    item_id = int(item_id or 0)
    if not item_id:
        return None
    row = item.get(world, item_id) if forge.item_belongs_to(world, uid, item_id) else None
    if row is None or item.item_type(world, int(row["item_template_id"])) != item.GEM:
        raise RpcError("fake", f"{item_id} is not the player's gem")
    text = dict(row["va_item_text"] or {})
    level = int(text.get("gem_imprint_lv") or 0)
    costs = {int(k): int(v) for k, v in
             dict(item.attr(world, int(row["item_template_id"]), "gem_imprint_cost") or {}).items()}
    info = load(world, uid)
    if level not in costs or info["carved_stone"] < costs[level]:
        raise RpcError("fake", "cannot imprint")
    add_carved_stone(world, uid, -costs[level])
    text["gem_imprint_lv"] = level + 1
    item.set_text(world, item_id, text)
    return None

