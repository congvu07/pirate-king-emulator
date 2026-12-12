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
#: lcserver ``guild_npc_id``: the guild club NPC, shown with the guild president's look.
GUILD_NPC_ID = 9001
#: ``GuildConf::GUILD_TEMPLATE_ID``: the town every guild club is laid out as; a club's town id is its guild id
#: (``GuildDef::MIN_GUILD_ID`` - ``MAX_GUILD_ID``).
CLUB_TEMPLATE_ID, MIN_GUILD_ID, MAX_GUILD_ID = 20, 10000, 1000000
ADD_PLAYER = "town.addPlayer"
DEL_PLAYER = "town.delPlayer"
MOVE = "town.move"
TRANSPORT = "town.transport"


@dataclass(eq=False)
class Presence:
    """A character standing in a town."""

    session: Session
    uid: int
    x: int
    y: int
    #: ``City::userInfoForEnterTown``: what other players are shown (name, look, guild...).
    info: dict[str, Any]
    #: the equipped pet walking behind (``petInfo``: pid, tid, name), its own position
    pet: dict[str, Any] | None = None
    pet_x: int = 0
    pet_y: int = 0

    def entry(self) -> dict[str, Any]:
        return {"uid": self.uid, "pid": 0, "x": self.x, "y": self.y, "extra": self.info}

    def entries(self) -> list[dict[str, Any]]:
        """The character and, behind it, its pet (lcserver's ``addSubPlayer``: ``extra`` uid, tid, pid, name)."""
        if self.pet is None:
            return [self.entry()]
        return [self.entry(), {"uid": self.uid, "pid": self.pet["pid"], "x": self.pet_x, "y": self.pet_y,
                               "extra": {"uid": self.uid, **self.pet}}]

    def gone(self) -> list[dict[str, Any]]:
        """``town.delPlayer`` entries for the character and its pet."""
        return [{"uid": self.uid, "pid": 0}] + ([{"uid": self.uid, "pid": self.pet["pid"]}] if self.pet else [])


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


def is_guild_club(town_id: int) -> bool:
    """``GuildUtil::isGuildClub``"""
    return MIN_GUILD_ID <= town_id <= MAX_GUILD_ID


def town_npcs(world: World, town_id: int) -> list[dict[str, Any]]:
    """The NPCs of a town (btstore ``NPC_TOWN``, the same list as lcserver's ``npc.csv``). The client looks up
    their name, picture and dialogue in its own data; it only needs the id. A guild club has its template's NPCs,
    the guild NPC wearing the president's name and look (``extra``)."""
    club = is_guild_club(town_id)
    template = CLUB_TEMPLATE_ID if club else town_id
    npcs = []
    for npc_id, npc in world.table("NPC_TOWN").items():
        if int(npc["townId"]) != template or (int(npc_id) == GUILD_NPC_ID and not club):
            continue
        entry: dict[str, Any] = {"uid": int(npc_id), "pid": 0, "x": int(npc["x"]), "y": int(npc["y"])}
        if int(npc_id) == GUILD_NPC_ID:
            from . import guild, user

            president = guild._guild(world, town_id)["president_uid"]
            fields = user.get_fields(world, president, ["uname", "utid"])
            entry["extra"] = {"name": fields["uname"], "tid": int(fields["utid"])}
        npcs.append(entry)
    return npcs


def pet_info(world: World, uid: int) -> dict[str, Any] | None:
    """``EnPet::getUserCurPet`` as ``userInfoForEnterTown``'s ``petInfo``: the equipped pet, or None."""
    from . import pet

    row = pet.load(world, uid, create=False)
    current = row["va_pet_info"].get(int(row["cur_pet"])) if row and row["cur_pet"] else None
    if current is None:
        return None
    tid = int(current["tid"])
    return {"pid": int(current["id"]), "tid": tid, "name": world.table("PET")[tid]["name"]}


def user_info_for_town(world: World, uid: int) -> dict[str, Any]:
    """``City::userInfoForEnterTown`` (the equipped pet travels as the presence's own entry, see ``Presence``)."""
    from . import achievements, dress, guild, ride, user

    fields = user.get_fields(world, uid, ["uname", "utid", "show_dress", "master_hid"])
    info: dict[str, Any] = {"name": fields["uname"], "tid": int(fields["utid"])}
    title_id = achievements.shown_title(world, uid)
    if title_id:
        info["title"] = title_id
        if int((world.table("TITLE").get(title_id) or {}).get("nohiden") or 0):
            info["alwaysShow"] = True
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
    me = Presence(session, uid, x, y, user_info_for_town(world, uid), pet_info(world, uid), x, y)
    others = list(world.towns.get(town_id, {}).values())
    world.towns.setdefault(town_id, {})[uid] = me
    session.values[SESSION_TOWN] = town_id
    seen = _seen(session)
    seen.clear()
    shown: list[dict[str, Any]] = []
    for other in others:
        if len(shown) < _limit(session):
            shown += other.entries()
            seen.add(other.uid)
        if len(_seen(other.session)) < _limit(other.session):
            _seen(other.session).add(uid)
            _send(session, other.session, ADD_PLAYER, me.entries())
    own_pet = me.entries()[1:]  # the client draws its own pet from this entry too
    _send(session, session, ADD_PLAYER, town_npcs(world, town_id) + shown + own_pet)


def leave(session: Session) -> int:
    """lcserver's ``leaveTown``: take the character out of its town and tell those who saw it. Returns the town."""
    world, uid = session.world, session.uid
    town_id = current_town(session)
    session.values.pop(SESSION_TOWN, None)
    _seen(session).clear()
    people = world.towns.get(town_id, {})
    me = people.pop(uid, None) if uid is not None else None
    if me is None:
        return town_id
    for other in people.values():
        if me.uid in _seen(other.session):
            _seen(other.session).discard(me.uid)
            _send(session, other.session, DEL_PLAYER, me.gone())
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
    from . import achievements

    achievements.notify(world, uid, achievements.ARRIVE_TOWN, town_id)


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
    character get the same path. ``pid`` is the character's pet walking (0: the character)."""
    world, uid = session.world, session.uid
    town_id = current_town(session)
    me = world.towns.get(town_id, {}).get(uid or 0)
    points = [int(p) for p in (path.values() if isinstance(path, dict) else path or [])]
    pid = int(pid)
    if me is None or not points or len(points) > MAX_MOVE_COUNT:
        return
    if pid and (me.pet is None or pid != me.pet["pid"]):
        return  # not the pet it has out
    x, y = split_xy(points[-1])
    if not is_valid_coordinate(world, town_id, x, y):
        raise RpcError("fake", f"bad position {x},{y} in town {town_id}")
    if pid:
        me.pet_x, me.pet_y = x, y
    else:
        me.x, me.y = x, y
    for other in world.towns[town_id].values():
        if other is not me and me.uid in _seen(other.session):
            _send(session, other.session, MOVE, [me.uid, pid, points])


def change_pet(session: Session) -> None:
    """``RPCContext::addPet`` / ``delPet`` (pet equipped or put away): the pet in town is swapped; the character
    and those who see it are told."""
    world, uid = session.world, session.uid
    me = world.towns.get(current_town(session), {}).get(uid or 0)
    if me is None:
        return
    old, new = me.pet, pet_info(world, me.uid)
    if old == new:
        return
    viewers = [o for o in world.towns[current_town(session)].values()
               if o is me or me.uid in _seen(o.session)]
    if old is not None:
        for other in viewers:
            _send(session, other.session, DEL_PLAYER, [{"uid": me.uid, "pid": old["pid"]}])
    me.pet, me.pet_x, me.pet_y = new, me.x, me.y
    if new is not None:
        for other in viewers:
            _send(session, other.session, ADD_PLAYER, me.entries()[1:])


def transport(session: Session, x: int, y: int) -> None:
    """``RPCContext::transport``: the character is put at (x, y) of its town; it and those who see it are told
    (``town.transport``: ``[uid, pid, [x << 16 | y]]``)."""
    world, uid = session.world, session.uid
    me = world.towns.get(current_town(session), {}).get(uid or 0)
    if me is None:
        return
    me.x, me.y = x, y
    payload = [me.uid, 0, [x << 16 | y]]
    _send(session, session, TRANSPORT, payload)
    for other in world.towns[current_town(session)].values():
        if other is not me and me.uid in _seen(other.session):
            _send(session, other.session, TRANSPORT, payload)


@rpc("town.hide")
def hide(session: Session, hidden: Any) -> None:
    """lcserver's ``town.hide``: stop (or start) showing the other characters. 🧪 the client sends ``!show``;
    lcserver's handling is unknown, so this only applies from the next town entered."""
    session.values[SESSION_HIDE] = bool(hidden)
