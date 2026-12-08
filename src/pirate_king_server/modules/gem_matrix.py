"""The gem board (``rpcfw/module/gemmatrix``): an 8 × 8 board of gems, 10 plays a day; its score and elite points
show on the exploring screen.

Ported: ``getInfo`` (the board is made on first use, the daily plays reset at 4:00). Not ported: playing the board
(``explode``, ``levelUp``, ``getScore``).
"""

from __future__ import annotations

import random
import time
from typing import Any

from ..rpc import Session, rpc
from ..util import is_same_day
from ..world import World

TABLE = "t_gem_matrix"
FIELDS = ["uid", "score", "count", "elite", "level", "todaybomb", "optime", "va_info"]
DAILY_COUNT = 10
BOMB = 22


def create_matrix(level: int) -> dict[str, int]:
    """``creatematrix``: one cell in ten is a bomb (22); the others are gems 1-21 (101-121 on level 2)."""
    base = 0 if level == 1 else 100
    return {f"{x},{y}": BOMB if random.randint(1, 1000) > 900 else random.randint(base + 1, base + 21)
            for y in range(8) for x in range(8)}


def get_info(world: World, uid: int) -> dict[str, Any]:
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    now = int(time.time())
    if row is None:
        row = {"uid": uid, "score": 0, "count": DAILY_COUNT, "elite": 0, "level": 1, "todaybomb": 0, "optime": now,
               "va_info": {"lucky": [], "matrix": create_matrix(1)}}
        world.database.insert(TABLE, row)
    if not is_same_day(int(row["optime"]), 14400, now):
        row.update(count=DAILY_COUNT, optime=now)
        world.database.update(TABLE, {"count": DAILY_COUNT, "optime": now}, [("uid", "=", uid)])
    return row


@rpc("gemmatrix.getInfo")
def rpc_get_info(session: Session) -> dict[str, Any]:
    assert session.uid is not None
    return get_info(session.world, session.uid)
