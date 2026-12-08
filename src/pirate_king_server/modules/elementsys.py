"""Element experience (``t_element_sys``): bought with ``purchaseExp.buyElementExp`` and poured into element stones
with ``forge.elementFuseExp``.

The row is the element match-3 game's (``rpcfw/module/elementsys``), ported below. 🧪 rpcfw sold experience without
checking the payment or the purchases left (a counter it never reset), and let plays and moves go below zero; here
they are checked.
"""

from __future__ import annotations

import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import item, user

TABLE = "t_element_sys"
#: ``buyElementExp``: type → (belly, gold, experience)
PURCHASES = {1: (200000, 0, 500), 2: (0, 600, 150), 3: (0, 6000, 1500), 4: (0, 60000, 15000)}
INITIAL_TIMES = [0, 5, 20, 20, 20]


def _matrix() -> dict[str, list[int]]:
    """``ElementSysLogic::creatematrix``: an 8 × 7 board of stones 1–6 with one black stone."""
    black = f"{random.randint(0, 7)},{random.randint(0, 6)}"
    return {f"{x},{y}": [7, 1] if f"{x},{y}" == black else [random.randint(1, 6)]
            for y in range(7) for x in range(8)}


def load(world: World, uid: int) -> dict[str, Any]:
    """The row, made as ``insertDefault`` did on first use."""
    row = world.database.select_one(TABLE, ["element_exp", "va_info"], [("uid", "=", uid)])
    if row is None:
        row = {"element_exp": 0, "va_info": {"matrix": _matrix(), "times": list(INITIAL_TIMES)}}
        world.database.insert(TABLE, {"uid": uid, "element_score": 0, "playtimes": 3, "movetimes": 15,
                                      "refreshtimes": 5, "goldrefreshtimes": 0, "time": int(time.time()), **row})
    va = dict(row["va_info"] or {})
    times = va.get("times") or INITIAL_TIMES
    va["times"] = [int(t) for t in (times.values() if isinstance(times, dict) else times)]
    return {"element_exp": int(row["element_exp"]), "va_info": va}


def _save(world: World, uid: int, row: dict[str, Any]) -> None:
    world.database.update(TABLE, row, [("uid", "=", uid)])


@rpc("purchaseExp.getInfo")
def get_info(session: Session) -> dict[str, Any]:
    assert session.uid is not None
    row = load(session.world, session.uid)
    return {"exp": row["element_exp"], "times": row["va_info"]["times"]}


@rpc("purchaseExp.buyElementExp")
def buy_element_exp(session: Session, kind: Any) -> dict[str, Any]:
    world, uid, kind = session.world, session.uid, int(kind)
    assert uid is not None
    if kind not in PURCHASES:
        raise RpcError("fake", f"no purchase {kind}")
    row = load(world, uid)
    if row["va_info"]["times"][kind] <= 0:
        raise RpcError("fake", "no purchase left")
    belly, gold, exp = PURCHASES[kind]
    if belly and not user.add_resource(world, uid, "belly_num", -belly):
        raise RpcError("fake", "not enough belly")
    if gold and not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "not enough gold")
    row["element_exp"] += exp
    row["va_info"]["times"][kind] -= 1
    _save(world, uid, row)
    return {"exp": row["element_exp"], "times": row["va_info"]["times"]}


def next_level_exp(world: World, stone: dict[str, Any]) -> int:
    """``ElementItem::getNextLevelExp``: the experience missing for the next level (-1 at the top)."""
    template_id = int(stone["item_template_id"])
    level = item.element_level(world, stone)
    if level >= int(item.attr(world, template_id, "max_level")):
        return -1
    table = world.table("EXP_TBL")[int(item.attr(world, template_id, "level_table"))]
    exp = int((stone["va_item_text"] or {}).get("exp") or 0)
    spent = sum(int(table[i]) for i in range(item.ELEMENT_MIN_LEVEL + 1, level + 1))
    return int(table[level + 1]) - (exp - spent)


@rpc("forge.elementFuseExp")
def element_fuse_exp(session: Session, item_id: Any) -> dict[str, Any]:
    """Pour element experience into a stone, up to its next level (or all there is)."""
    world, uid = session.world, session.uid
    assert uid is not None
    refused = {"levelup_success": False, "cost_exp": 0}
    stone = item.get(world, int(item_id))
    if stone is None or item.item_type(world, int(stone["item_template_id"])) != item.ELEMENT:
        return refused
    cost = next_level_exp(world, stone)
    if cost < 0:
        return refused
    row = load(world, uid)
    cost = min(cost, row["element_exp"])
    row["element_exp"] -= cost
    _save(world, uid, row)
    text = dict(stone["va_item_text"] or {})
    text["exp"] = int(text.get("exp") or 0) + cost
    item.set_text(world, int(item_id), text)
    return {"levelup_success": True, "cost_exp": cost}


# -- the element match-3 game (``ElementSysLogic``) -----------------------------------------------------------------
#: ``SwitchDef::ELEMENT``; daily plays / moves / free reshuffles; ``clear(1)``'s price and score
SWITCH_ELEMENT = 61
PLAYS, MOVES, REFRESHES = 3, 15, 5
CLEAR_GOLD, CLEAR_GOLD_SCORE = 200, 370
WIDTH, HEIGHT = 8, 7
#: ``ElementSysLogic::testmatrix``: the board ``clear(1)`` leaves (value, flag) by row
_TEST_ROWS = [
    "1.0 1.0 1.0 1.0 2.0 3.0 4.0 5.0", "1.0 2.0 1.0 5.0 1.0 3.0 1.0 6.0", "1.0 5.0 4.0 1.0 2.0 1.0 4.0 5.0",
    "2.0 4.0 1.1 1.0 2.0 3.0 1.0 6.0", "3.0 1.1 3.1 5.1 1.0 3.0 1.0 5.0", "1.0 2.0 1.1 1.0 2.0 1.0 4.0 6.0",
    "1.0 3.0 1.0 3.0 1.0 3.0 1.0 7.1",
]
FULL = ["uid", "element_exp", "element_score", "playtimes", "movetimes", "refreshtimes", "goldrefreshtimes",
        "time", "va_info"]


def _test_matrix() -> dict[str, list[int]]:
    return {f"{x},{y}": [int(n) for n in cell.split(".")]
            for y, row in enumerate(_TEST_ROWS) for x, cell in enumerate(row.split())}


def game_info(world: World, uid: int) -> dict[str, Any]:
    """``getGameInfo``: the row (made on first use), with the day's plays, moves and reshuffles given back."""
    load(world, uid)
    row = world.database.select_one(TABLE, FULL, [("uid", "=", uid)])
    assert row is not None
    for key in FULL[:-1]:
        row[key] = int(row[key])
    row["va_info"] = load(world, uid)["va_info"]
    row["va_info"]["matrix"] = {str(k): [int(v) for v in (c.values() if isinstance(c, dict) else c)]
                                for k, c in dict(row["va_info"].get("matrix") or {}).items()}
    if not is_same_day(row["time"]):
        row.update(playtimes=PLAYS, movetimes=MOVES, refreshtimes=REFRESHES, time=int(time.time()))
    return row


def _save_game(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: row[k] for k in FULL[1:]}, [("uid", "=", row["uid"])])


def _matches(matrix: dict[str, list[int]]) -> list[list[str]]:
    """``lookForMatches``: runs of 3 or more equal stones, rows first, then columns."""
    found: list[list[str]] = []
    for horizontal in (True, False):
        outer, inner = (HEIGHT, WIDTH) if horizontal else (WIDTH, HEIGHT)
        for a in range(outer):
            b = 0
            while b < inner:
                x, y = (b, a) if horizontal else (a, b)
                run = [f"{x},{y}"]
                for i in range(1, inner - b):
                    nx, ny = (x + i, y) if horizontal else (x, y + i)
                    if matrix.get(f"{nx},{ny}") != matrix.get(f"{x},{y}"):
                        break
                    run.append(f"{nx},{ny}")
                if len(run) > 2:
                    found.append(run)
                    b += len(run) - 1
                b += 1
    return found


def score(matches: list[list[str]]) -> int:
    """``calcScore``: ``floor(stones × 200 / 30)`` a match, plus 15 + 5 per match past the second for combos (up to
    30 matches)."""
    total = sum(len(run) * 200 // 30 for run in matches)
    if 1 < len(matches) <= 30:
        total += 5 + 5 * len(matches)
    return total


def _uid(session: Session) -> int:
    from . import switch

    assert session.uid is not None
    if not switch.is_open(session.world, session.uid, SWITCH_ELEMENT):
        raise RpcError("fake", "elements are not open")
    return session.uid


@rpc("elementsys.getGameInfo")
def get_game_info(session: Session) -> dict[str, Any]:
    result = game_info(session.world, _uid(session))
    result["guidestatus"] = 1
    return result


@rpc("elementsys.moveStone")
def move_stone(session: Session, old_pos: Any, new_pos: Any) -> dict[str, Any]:
    """The black stone at ``new_pos`` swaps with ``old_pos`` (as rpcfw: the old place takes the new one's stone and the
    new place becomes black); the last move of a play scores it."""
    world, uid = session.world, _uid(session)
    row = game_info(world, uid)
    matrix = row["va_info"]["matrix"]
    if row["movetimes"] <= 0 or str(old_pos) not in matrix or str(new_pos) not in matrix:
        raise RpcError("fake", "no move left")
    matrix[str(old_pos)] = matrix[str(new_pos)]
    matrix[str(new_pos)] = [7, 1]
    row["movetimes"] -= 1
    _save_game(world, row)
    result = {"playtimes": row["playtimes"], "movetimes": row["movetimes"]}
    if row["movetimes"] == 0:
        _clear(world, uid, None)
    return result


def _clear(world: World, uid: int, kind: Any) -> dict[str, Any]:
    row = game_info(world, uid)
    result: dict[str, Any] = {}
    if row["playtimes"] <= 0:
        raise RpcError("fake", "no play left today")
    if kind is not None and int(kind) == 1:
        if not user.add_resource(world, uid, "gold_num", -CLEAR_GOLD):
            raise RpcError("fake", "not enough gold")
        gained = CLEAR_GOLD_SCORE
        row["va_info"]["matrix"] = _test_matrix()
        result["va_info"] = {"matrix": row["va_info"]["matrix"]}
    else:
        gained = score(_matches(row["va_info"]["matrix"]))
        result.update(stauts=1, clearData=[[], [], []])
    row["playtimes"] -= 1
    row["movetimes"] = 0 if row["playtimes"] == 0 else MOVES
    row["element_score"] += gained
    _save_game(world, row)
    result.update(playtimes=row["playtimes"], movetimes=row["movetimes"], element_score=row["element_score"])
    return result


@rpc("elementsys.clear")
def clear(session: Session, kind: Any = None) -> dict[str, Any]:
    """Score the board and end the play (1: for 200 gold, a fixed 370 and the preset board)."""
    return _clear(session.world, _uid(session), kind)


@rpc("elementsys.refresh")
def refresh(session: Session) -> Any:
    """A new board: 5 free a day, then 5 gold × the gold reshuffles so far."""
    world, uid = session.world, _uid(session)
    row = game_info(world, uid)
    gold = 0
    if row["refreshtimes"] <= 0:
        row["goldrefreshtimes"] += 1
        gold = 5 * row["goldrefreshtimes"]
    else:
        row["refreshtimes"] -= 1
    if gold and not user.add_resource(world, uid, "gold_num", -gold):
        return "err"
    row["va_info"]["matrix"] = _matrix()
    _save_game(world, row)
    return row
