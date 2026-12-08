"""Towns (``rpcfw/module/city``) and the characters walking in them (the town part of the C++ ``lcserver``)."""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World

#: ``TownConfig``
DEFAULT_TOWN_ID = 1
GUILD_TOWN_ID = 20
DEFAULT_ENTER_TOWN_LIST = [DEFAULT_TOWN_ID]


class TownType:
    NORMAL_TOWN = 1
    GUILD_CLUB = 2
    BOSS_TOWN = 3
    ABYSS_TOWN = 4


def combine_xy(x: int, y: int) -> int:
    """``UserLogic::combineInt``: the ``last_xy`` column packs x in the high 16 bits."""
    return (x << 16) | y


def split_xy(xy: int) -> tuple[int, int]:
    return xy >> 16, xy & 0xFFFF


def _town(world: World, town_id: int) -> dict[str, Any]:
    town = world.table("TOWN").get(town_id)
    if not isinstance(town, dict):
        raise RpcError("fake", f"invalid town_id {town_id}")
    return town


def birth_coordinate(world: World, town_id: int) -> tuple[int, int]:
    """``City::getTownBirthCoordinate``: a random point inside the town's birth area."""
    birth = _town(world, town_id).get("town_birth_coordinate")
    if not isinstance(birth, dict):
        raise RpcError("fake", f"town {town_id} has no birth coordinate")
    x_range, y_range = birth["x"], birth["y"]
    return random.randint(int(x_range[0]), int(x_range[1])), random.randint(int(y_range[0]), int(y_range[1]))


def is_valid_coordinate(world: World, town_id: int, x: int, y: int) -> bool:
    """``City::isValidateCoordinate``"""
    town = _town(world, town_id)
    width, height = int(town["town_width"]), int(town["town_height"])
    return 0 < x < width and 0 < y < height


# -- towns as places to walk around ---------------------------------------------------------------------------------
# rpcfw's City class decided whether a character may enter a town; the C++ connection server (lcserver) then kept
# the characters of each town, relayed their movements and told everyone who came and went, as ``town.addPlayer`` /
# ``town.delPlayer`` / ``town.move`` pushes. lcserver is not ported code-for-code (its source is not available):
# what it sends is taken from the client (TownModule.swf: ``TownProxy``, ``TownMediator``) and its config
# (``lcserver/conf``).

#: ``TownDef``
TOWN_TYPE_CAN_MOVEIN = 1
TOWN_TYPE_NOT_MOVEIN = 2
ENTER_TABLE = "t_user_enter_town"
SESSION_TOWN = "global.townId"
SESSION_LAST_TOWN = "global.lastTownId"
SESSION_HIDE = "town.hide"
SESSION_SEEN = "town.seen"
#: lcserver ``max_visible_count``: no one sees more than this many other characters.
MAX_VISIBLE_COUNT = 50
#: lcserver ``max_move_count``: the longest path one ``town.move`` may carry.
MAX_MOVE_COUNT = 100
#: lcserver ``guild_npc_id``: the guild club NPC, shown with the guild leader's look (guild clubs are not ported).
GUILD_NPC_ID = 9001
ADD_PLAYER = "town.addPlayer"
DEL_PLAYER = "town.delPlayer"
MOVE = "town.move"


@dataclass(eq=False)
class Presence:
    """A character standing in a town."""

    session: Session
    uid: int
    x: int
    y: int
    #: ``City::userInfoForEnterTown``: what other players are shown (name, look, guild...).
    info: dict[str, Any]

    def entry(self) -> dict[str, Any]:
        return {"uid": self.uid, "pid": 0, "x": self.x, "y": self.y, "extra": self.info}


def _send(current: Session, target: Session, name: str, payload: Any) -> None:
    """A push to ``target``: queued if it is the requester (it goes out after the response), sent now otherwise."""
    if target is current:
        current.values.setdefault("push.pending", []).append((name, payload))
    else:
        asyncio.ensure_future(target.push(name, payload))


def _limit(session: Session) -> int:
    """How many other characters ``session`` is shown (``global.visibleCount``, capped by lcserver)."""
    if session.values.get(SESSION_HIDE):
        return 0
    return min(int(session.values.get("global.visibleCount", MAX_VISIBLE_COUNT)), MAX_VISIBLE_COUNT)


def _seen(session: Session) -> set[int]:
    seen: set[int] = session.values.setdefault(SESSION_SEEN, set())
    return seen


def town_npcs(world: World, town_id: int) -> list[dict[str, Any]]:
    """The NPCs of a town (btstore ``NPC_TOWN``, the same list as lcserver's ``npc.csv``). The client looks up
    their name, picture and dialogue in its own data; it only needs the id."""
    return [
        {"uid": int(npc_id), "pid": 0, "x": int(npc["x"]), "y": int(npc["y"])}
        for npc_id, npc in world.table("NPC_TOWN").items()
        if int(npc["townId"]) == town_id and int(npc_id) != GUILD_NPC_ID
    ]


def user_info_for_town(world: World, uid: int) -> dict[str, Any]:
    """``City::userInfoForEnterTown``. Titles (achievements) and pets are not ported, so they are left out."""
    from . import dress, guild, ride, user

    fields = user.get_fields(world, uid, ["uname", "utid", "show_dress", "master_hid"])
    info: dict[str, Any] = {"name": fields["uname"], "tid": int(fields["utid"])}
    info.update(guild.login_info(world, uid))
    if fields["show_dress"]:
        info["dress"] = user._master_dress_template(world, int(fields["master_hid"]))
        info["imageDress"] = {0: {"template_id": dress.get_room_info(world, uid)["cur_dress"]}}
    info["rideid"] = ride.get_info(world, uid)["cur_ride"]
    return info


def current_town(session: Session) -> int:
    return int(session.values.get(SESSION_TOWN) or 0)


def position(session: Session) -> tuple[int, int, int] | None:
    """(town, x, y) of a character standing in a town."""
    town_id = current_town(session)
    presence = session.world.towns.get(town_id, {}).get(session.uid or 0)
    return (town_id, presence.x, presence.y) if presence else None


def _join(session: Session, town_id: int, x: int, y: int) -> None:
    world, uid = session.world, session.uid
    assert uid is not None
    me = Presence(session, uid, x, y, user_info_for_town(world, uid))
    others = list(world.towns.get(town_id, {}).values())
    world.towns.setdefault(town_id, {})[uid] = me
    session.values[SESSION_TOWN] = town_id
    seen = _seen(session)
    seen.clear()
    shown: list[dict[str, Any]] = []
    for other in others:
        if len(shown) < _limit(session):
            shown.append(other.entry())
            seen.add(other.uid)
        if len(_seen(other.session)) < _limit(other.session):
            _seen(other.session).add(uid)
            _send(session, other.session, ADD_PLAYER, [me.entry()])
    _send(session, session, ADD_PLAYER, town_npcs(world, town_id) + shown)


def leave(session: Session) -> int:
    """lcserver's ``leaveTown``: take the character out of its town and tell those who saw it. Returns the town."""
    world, uid = session.world, session.uid
    town_id = current_town(session)
    session.values.pop(SESSION_TOWN, None)
    _seen(session).clear()
    people = world.towns.get(town_id, {})
    if uid is None or people.pop(uid, None) is None:
        return town_id
    for other in people.values():
        if uid in _seen(other.session):
            _seen(other.session).discard(uid)
            _send(session, other.session, DEL_PLAYER, [{"uid": uid, "pid": 0}])
    if not people:
        world.towns.pop(town_id, None)
    return town_id


def enter_town_list(world: World, uid: int) -> list[int]:
    """``City::getEnterTownList``: the towns the character moved into, plus the starting town."""
    rows = world.database.select(ENTER_TABLE, ["town_id"], [("uid", "=", uid)])
    towns = [int(r["town_id"]) for r in rows]
    return towns + [t for t in DEFAULT_ENTER_TOWN_LIST if t not in towns]


def _add_enter_town(world: World, uid: int, town_id: int) -> None:
    if town_id in enter_town_list(world, uid):
        raise RpcError("fake", f"town {town_id} already entered")
    world.database.insert(ENTER_TABLE, {"uid": uid, "town_id": town_id})


def can_move_in(world: World, uid: int, town_id: int) -> bool:
    """``City::canMoveInTown``"""
    from . import task, user

    town = _town(world, town_id)
    if int(town["town_type"]) != TOWN_TYPE_CAN_MOVEIN:
        return False
    req = town.get("town_enter_req") or {}
    if "town_enter_req_army_id" in req:
        from . import copy

        armies = req["town_enter_req_army_id"]
        for army_id in armies.values() if isinstance(armies, dict) else armies or []:
            if not copy.is_enemy_defeated(world, uid, int(army_id)):
                return False
    task_id = int(req.get("town_enter_req_accept_task_id") or 0)
    if task_id and task_id not in task.QuestBook(world, uid).accept:
        return False
    if user.master_level(world, uid) < int(req.get("town_enter_req_user_level") or 0):
        return False
    return not (req.get("town_enter_req_group") and not user.get_fields(world, uid, ["group_id"])["group_id"])


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("city.checkEnter")
def check_enter(session: Session, town_id: Any) -> bool:
    """``City::checkEnter``: true when not standing in any town."""
    return not current_town(session)


@rpc("city.enterTownList")
def get_enter_town_list(session: Session) -> list[int]:
    assert session.uid is not None
    return enter_town_list(session.world, session.uid)


@rpc("city.enterTown")
def enter_town(session: Session, town_id: Any, x: Any, y: Any) -> None:
    """``City::enterTown`` + lcserver's ``enterTown``. The character receives the town's NPCs and the characters it
    can see as ``town.addPlayer``; those who can see it receive it."""
    world, uid = session.world, session.uid
    assert uid is not None
    town_id, x, y = int(town_id), int(x), int(y)
    if town_id not in world.table("TOWN"):
        raise RpcError("fake", f"invalid town_id {town_id}")
    if town_id not in enter_town_list(world, uid):
        if int(_town(world, town_id)["town_type"]) != TOWN_TYPE_NOT_MOVEIN:
            raise RpcError("fake", f"town {town_id} not moved into")
        _add_enter_town(world, uid, town_id)
    if not is_valid_coordinate(world, town_id, x, y):
        x, y = birth_coordinate(world, town_id)  # 🧪 lcserver's handling of a bad position is unknown
    if current_town(session):
        leave(session)
    _join(session, town_id, x, y)


@rpc("city.leaveTown")
def leave_town(session: Session, *_: Any) -> None:
    """``City::leaveTown`` (the client may pass the town it goes to next; only it uses that)."""
    town_id = leave(session)
    if town_id:
        session.values[SESSION_LAST_TOWN] = town_id


@rpc("city.moveInTown")
def move_in_town(session: Session, town_id: Any) -> dict[str, Any]:
    """``City::moveInTown``: settle in a new town (from the world map); the main ship moves into the town's
    harbour (``Port::moveIntoPort``)."""
    from . import port, user

    world, uid, town_id = session.world, session.uid, int(town_id)
    assert uid is not None
    if town_id in enter_town_list(world, uid) or not can_move_in(world, uid, town_id):
        return {"movein_success": False}
    port.move_into_town(world, uid, town_id)
    _add_enter_town(world, uid, town_id)
    return {"movein_success": True, "belly": user.get_fields(world, uid, ["belly_num"])["belly_num"]}


@rpc("town.move")
def move(session: Session, pid: Any, path: Any) -> None:
    """lcserver's ``town.move``: walk along ``path`` (points packed as ``x << 16 | y``); those who see the
    character get the same path. Pet moves (``pid`` != 0) are ignored: pets are not ported."""
    world, uid = session.world, session.uid
    town_id = current_town(session)
    me = world.towns.get(town_id, {}).get(uid or 0)
    points = [int(p) for p in (path.values() if isinstance(path, dict) else path or [])]
    if me is None or int(pid) or not points or len(points) > MAX_MOVE_COUNT:
        return
    x, y = split_xy(points[-1])
    if not is_valid_coordinate(world, town_id, x, y):
        raise RpcError("fake", f"bad position {x},{y} in town {town_id}")
    me.x, me.y = x, y
    for other in world.towns[town_id].values():
        if other is not me and me.uid in _seen(other.session):
            _send(session, other.session, MOVE, [me.uid, 0, points])


@rpc("town.hide")
def hide(session: Session, hidden: Any) -> None:
    """lcserver's ``town.hide``: stop (or start) showing the other characters. 🧪 the client sends ``!show``;
    lcserver's handling is unknown, so this only applies from the next town entered."""
    session.values[SESSION_HIDE] = bool(hidden)
