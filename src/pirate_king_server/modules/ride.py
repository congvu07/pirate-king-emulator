"""Mounts (``rpcfw/module/ride``, ``t_user_ride``): every character owns mounts 1-3, items add more
(``use_mount_template_id``); ``mount`` / ``disMount`` choose the one ridden (``user.getUser`` reports it); a one-time
collection reward (mount item 2400026). ``getCellectInfo`` and ``setShowStatus`` were empty in rpcfw.

🧪 Only owned mounts can be ridden (rpcfw took any id)."""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World

TABLE = "t_user_ride"
#: ``RideLogic::insertDefault``: every character owns mounts 1-3.
DEFAULT_RIDES = [1, 2, 3]
COLLECT_REWARD = 2400026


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


def owned(row: dict[str, Any]) -> list[int]:
    return [int(r) for r in (dict(row["va_ridids"]).values() if isinstance(row["va_ridids"], dict)
                             else row["va_ridids"] or [])]


def add_ride(world: World, uid: int, ride_id: int) -> bool:
    """``RideLogic::addRide``: False when already owned."""
    rides = owned(get_info(world, uid))
    if ride_id in rides:
        return False
    world.database.update(TABLE, {"va_ridids": [*rides, ride_id]}, [("uid", "=", uid)])
    return True


@rpc("ride.mount")
def mount(session: Session, ride_id: Any) -> None:
    assert session.uid is not None
    ride_id = int(ride_id)
    if ride_id not in owned(get_info(session.world, session.uid)):
        raise RpcError("fake", f"mount {ride_id} is not owned")
    session.world.database.update(TABLE, {"cur_ride": ride_id}, [("uid", "=", session.uid)])


@rpc("ride.disMount")
def dis_mount(session: Session) -> None:
    assert session.uid is not None
    get_info(session.world, session.uid)
    session.world.database.update(TABLE, {"cur_ride": 0}, [("uid", "=", session.uid)])


@rpc("ride.getCellectInfo")
def get_cellect_info(session: Session) -> None:
    return None


@rpc("ride.setShowStatus")
def set_show_status(session: Session, *_: Any) -> None:
    return None


@rpc("ride.receiveCellectReward")
def receive_cellect_reward(session: Session, *_: Any) -> Any:
    from . import bag

    world, uid = session.world, session.uid
    assert uid is not None
    if int(get_info(world, uid)["receiveCellectReward"] or 0) > 0:
        return "err"
    the_bag = bag.Bag(world, uid)
    if not the_bag.add_by_template(COLLECT_REWARD, 1):
        return "err"
    world.database.update(TABLE, {"receiveCellectReward": int(time.time())}, [("uid", "=", uid)])
    return the_bag.update()
