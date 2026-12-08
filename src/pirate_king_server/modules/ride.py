"""Mounts (``rpcfw/module/ride``). Only the stored state, which ``user.getUser`` reports."""

from __future__ import annotations

from typing import Any

from ..rpc import Session, rpc
from ..world import World

TABLE = "t_user_ride"
#: ``RideLogic::insertDefault``: every character owns mounts 1-3.
DEFAULT_RIDES = [1, 2, 3]


def get_info(world: World, uid: int) -> dict[str, Any]:
    """``RideLogic::getInfo``."""
    db = world.database
    row = db.select_one(TABLE, None, [("uid", "=", uid)])
    if row is None:
        db.insert(TABLE, {"uid": uid, "va_ridids": list(DEFAULT_RIDES)}, ignore=True)
        row = db.select_one(TABLE, None, [("uid", "=", uid)])
        assert row is not None
    return row


@rpc("ride.getInfo")
def ride_info(session: Session) -> dict[str, Any]:
    """``Ride::getInfo``: the mounts owned (``ridids``), the one ridden and whether it shows."""
    assert session.uid is not None
    row = get_info(session.world, session.uid)
    return {"cur_ride": row["cur_ride"], "is_show": row["is_show"], "ridids": row["va_ridids"] or []}
