"""The gem board (``rpcfw/module/gemmatrix``, ``t_gem_matrix``); switch 49.

An 8 × 8 board of gems (1-21, or 101-121 on the second board) with one cell in ten a bomb (22). Blowing up a square
(3 × 3 for 10,000 belly, 5 × 5 for 30 gold, 7 × 7 for 75 gold; 100 gold clears the whole board) scores every cell
cleared (``GEM_JIFEN``: score and gem experience; gem 121 also 10 elite points); bombs caught blow up their own 3 × 3,
the columns fall and new cells come in from the top (at most 10 new bombs a day). ``levelUp`` moves to the second
board, scoring the first. Score and elite are spent in the gem exchange and shown on the exploring screen; items add
to them (``use_gem_score``, ``use_gem_essence``). 10 plays a day are shown, as in rpcfw, which never checked them.

🧪 Changed from rpcfw: unknown square sizes are refused (rpcfw blew a free one); ``levelUp`` works once and keeps the
new board (rpcfw answered a new board it did not save, and could be repeated to score the whole board again and
again); a column with no cleared cell is left alone."""

from __future__ import annotations

import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import switch, user

TABLE = "t_gem_matrix"
FIELDS = ["uid", "score", "count", "elite", "level", "todaybomb", "optime", "va_info"]
SWITCH_GEM_MATRIX = 49
DAILY_COUNT = 10
BOMB = 22
ELITE_GEM, ELITE_POINTS = 121, 10
BOMBS_A_DAY = 10
SIZE = 8
#: square size -> (belly, gold); 8 clears the board
COSTS = {3: (10000, 0), 5: (0, 30), 7: (0, 75), 8: (0, 100)}
WHOLE_BOARD = 8


def _roll() -> int:
    return random.randint(1, 1000)


def _gem(level: int) -> int:
    base = 0 if level == 1 else 100
    return random.randint(base + 1, base + 21)


def create_matrix(level: int) -> dict[str, int]:
    """``creatematrix``"""
    return {f"{x},{y}": BOMB if _roll() > 900 else _gem(level) for y in range(SIZE) for x in range(SIZE)}


def get_info(world: World, uid: int) -> dict[str, Any]:
    """The row (made on first use; the day's plays back at 04:00)."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    now = int(time.time())
    if row is None:
        row = {"uid": uid, "score": 0, "count": DAILY_COUNT, "elite": 0, "level": 1, "todaybomb": 0, "optime": now,
               "va_info": {"lucky": [], "matrix": create_matrix(1)}}
        world.database.insert(TABLE, row)
    info = dict(row)
    for key in FIELDS[:-1]:
        info[key] = int(info[key])
    va = dict(info["va_info"] or {})
    va["matrix"] = {str(k): int(v) for k, v in dict(va.get("matrix") or {}).items()}
    va.setdefault("lucky", [])
    info["va_info"] = va
    if not is_same_day(info["optime"], 14400, now):
        info.update(count=DAILY_COUNT, optime=now)
        _save(world, info)
    return info


def _save(world: World, info: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: info[k] for k in FIELDS[1:]}, [("uid", "=", info["uid"])])


def add_score_elite(world: World, uid: int, score: int = 0, elite: int = 0) -> None:
    """``updateScoreElite`` (items): never below 0."""
    info = get_info(world, uid)
    info["score"] = max(info["score"] + score, 0)
    info["elite"] = max(info["elite"] + elite, 0)
    _save(world, info)


def _uid(session: Session) -> int:
    if session.uid is None or not switch.is_open(session.world, session.uid, SWITCH_GEM_MATRIX):
        raise RpcError("fake", "the gem board is not open")
    return session.uid


def _points(world: World, cells: dict[str, int]) -> tuple[int, int, int]:
    """``getDisapperScore``: score, gem experience, elite."""
    table = world.table("GEM_JIFEN")
    score = sum(int(table[g][0]) for g in cells.values())
    elite = sum(ELITE_POINTS for g in cells.values() if g == ELITE_GEM)
    return score, score, elite


def _cleared(matrix: dict[str, int], size: int, pos: str) -> list[str]:
    """``getDissapperGems``: the square around ``pos`` and the squares of the bombs it catches, in order."""
    cleared: list[str] = []
    todo = [(size, pos)]
    while todo:
        found: list[str] = []
        for square, centre in todo:
            space = (square - 1) // 2
            cx, cy = (int(v) for v in centre.split(","))
            for y in range(cy - space, cy - space + square):
                for x in range(cx - space, cx - space + square):
                    if not (0 <= x < SIZE and 0 <= y < SIZE):
                        continue
                    key = f"{x},{y}"
                    if key not in cleared:
                        if matrix[key] == BOMB and key not in found:
                            found.append(key)
                        cleared.append(key)
        todo = [(3, key) for key in found]
    return cleared


def _collapse(info: dict[str, Any], matrix: dict[str, int], cleared: list[str]) -> dict[str, int]:
    """The columns fall over the cleared cells; new cells come in from the top."""
    board = dict(matrix)
    fresh: list[str] = []
    for x in sorted({int(k.split(",")[0]) for k in cleared}):
        rows = [int(k.split(",")[1]) for k in cleared if int(k.split(",")[0]) == x]
        low, high = min(rows), max(rows)
        distance = high - low + 1
        for y in range(high, -1, -1):
            if y - distance >= 0:
                board[f"{x},{y}"] = board[f"{x},{y - distance}"]
            else:
                fresh.append(f"{x},{y}")
    for key in fresh:
        if _roll() > 900 and info["todaybomb"] < BOMBS_A_DAY:
            board[key] = BOMB
            info["todaybomb"] += 1
        else:
            board[key] = _gem(info["level"])
    return board


@rpc("gemmatrix.getInfo")
def rpc_get_info(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    info = get_info(world, uid)
    return {"id": info["level"], "score": info["score"], "count": info["count"],
            "gemexp": int(user.get_fields(world, uid, ["gem_exp"])["gem_exp"]), "elite": info["elite"],
            "matrix": info["va_info"]["matrix"], "lucky": info["va_info"]["lucky"]}


@rpc("gemmatrix.getScore")
def get_score(session: Session) -> dict[str, int]:
    info = get_info(session.world, _uid(session))
    return {"score": info["score"], "elite": info["elite"]}


@rpc("gemmatrix.explode")
def explode(session: Session, size: Any, pos: Any = "0,0") -> Any:
    world, uid, size = session.world, _uid(session), int(size)
    if size not in COSTS:
        raise RpcError("fake", f"no square of {size}")
    belly, gold = COSTS[size]
    fields = user.get_fields(world, uid, ["belly_num", "gold_num"])
    if int(fields["gold_num"]) < gold or int(fields["belly_num"]) < belly:
        return "err"
    info = get_info(world, uid)
    matrix = info["va_info"]["matrix"]
    if size == WHOLE_BOARD:
        points = _points(world, matrix)
        board = create_matrix(info["level"])
    else:
        pos = str(pos)
        if pos not in matrix:
            raise RpcError("fake", f"no cell {pos}")
        cleared = _cleared(matrix, size, pos)
        points = _points(world, {k: matrix[k] for k in cleared})
        board = _collapse(info, matrix, cleared)
    if gold:
        user.add_resource(world, uid, "gold_num", -gold)
    if belly:
        user.add_resource(world, uid, "belly_num", -belly)
    info["count"] -= 1
    info["score"] += points[0]
    info["elite"] += points[2]
    info["va_info"]["matrix"] = board
    user.add_resource(world, uid, "gem_exp", points[1])
    _save(world, info)
    return {"score": info["score"], "gemexp": int(user.get_fields(world, uid, ["gem_exp"])["gem_exp"]),
            "elite": info["elite"], "newmatrix": board}


@rpc("gemmatrix.levelUp")
def level_up(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    info = get_info(world, uid)
    if info["level"] != 1:
        raise RpcError("fake", "already on the second board")
    score, gem_exp, elite = _points(world, info["va_info"]["matrix"])
    info["score"] += score
    info["elite"] += elite
    info["level"] = 2
    info["va_info"]["matrix"] = create_matrix(2)
    user.add_resource(world, uid, "gem_exp", gem_exp)
    _save(world, info)
    return {"id": info["level"], "score": info["score"],
            "gemexp": int(user.get_fields(world, uid, ["gem_exp"])["gem_exp"]), "elite": info["elite"],
            "newmatrix": info["va_info"]["matrix"]}
