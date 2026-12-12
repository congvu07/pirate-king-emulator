"""The abyss copies, team dungeons explored room by room (``rpcfw/module/abysscopy``; ``ABYSS_COPY``, ``ABYSS_ROOM``,
``ABYSS_TELEPORT``, ``ABYSS_TRIGGER``, ``ABYSS_ENEMY_ANCHOR``, ``ABYSS_ARMY``, ``ABYSS_QUESTION``, ``ABYSS_CARD``,
``ABYSS_USER``; ``t_abyss_copy_user``).

A week (from Saturday 4:00) brings ``baseChallengeNum`` challenges, up to ``maxChallengeNum``; more are bought with
gold (``buyChallengeNum``, the VIP's ``abyss_max_buy`` a week). A copy opens once its army of the main copies is beaten
(``preArmyId``) and the copy before it passed (``preAbyssCopyId``). ``create`` opens a team room (the lobby is
``group_battle``'s ``team.*``); ``team.start`` starts the run. Each room is a town of its own (``enterRoom``), with
teleports to the next rooms, boxes and vials (``onTrigger``: another trigger, fights and energy, attack or defence
bonuses, a question, a fight), questions (``onQuestion``) and enemies (``onArmy``: ``costFightNum`` fights and
``costEnergy`` energy, low energy weakening the attack, ``energBattleForceArr``; bosses keep their hp between fights).
Beating the copy's boss passes it: belly and experience by the score, items, and one challenge used; then 5 cards
(``dealCard``), turned over one after another (``flopCard``, from the second on for gold), one taken (``rewardCard``).
Leaving or logging off takes a turned card (or a random one).

The run lives in memory as rpcfw kept it in memcache; the in-run calls come as ``team.excute.abysscopy.*`` (lcserver
ran them for the team; ``rpc.core`` drops the prefix). Pushes: ``sc.abysscopy.start``, ``modifyObj``, ``modifyUser``,
``battleResult``, ``flopCard``, ``rewadCard``, ``copyPassed``, ``chat``.
"""

from __future__ import annotations

import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import bag, battle, city, copy, item, jewelry, switch, user

TABLE = "t_abyss_copy_user"
FIELDS = ["uid", "week_buy_num", "left_clg_num", "left_exe_num", "last_enter_time", "cur_copy_uuid", "va_abyss"]
#: ``AbyssCopyDef``
SESSION_COPY_UUID = "abyss.copyUUID"
COEF_BASE = 10000
COPY_CANT_ENTER, COPY_OPEN_ENTER = 2, 3
OBJ_BOX, OBJ_VIAL, OBJ_ENEMY, OBJ_TELEPORT, OBJ_TRIGGER = 4, 5, 6, 7, 101
TRIGGER_BOX, TRIGGER_VIAL = 0, 1
USE_ADD_NEW, USE_RECOVER, USE_GAIN, USE_QUESTION, USE_BATTLE, USE_PUZZLE = range(6)
QUESTION_BATTLE = 2
REWARD_FIGHT_NUM, REWARD_ENERGY, REWARD_BATTLE_GAIN = 1, 2, 3
PASS_AND = 2
OP_ADD, OP_DEL, OP_MODIFY = 1, 2, 3
ENEMY_SHOW, ENEMY_CAN_ATK = 1, 2
BOX_SHOW, BOX_CAN_OPEN, BOX_OPENED = 1, 2, 3
#: ``AbyssCopyConf``
CARD_NUM = 5
PUSH_START, PUSH_OBJ, PUSH_USER, PUSH_BATTLE, PUSH_FLOP, PUSH_REWARD, PUSH_PASSED, PUSH_CHAT = (
    "sc.abysscopy.start", "sc.abysscopy.modifyObj", "sc.abysscopy.modifyUser", "sc.abysscopy.battleResult",
    "sc.abysscopy.flopCard", "sc.abysscopy.rewadCard", "sc.abysscopy.copyPassed", "sc.abysscopy.chat")
#: ``SwitchDef::ABYSS_COPY``; ``BattleType::ABYSS_COPY``
SWITCH_ABYSS_COPY = 47
BATTLE_TYPE = 17
#: ``FrameworkConfig::WEEK_SECOND``; the week starts on Saturday at 4:00 (``MyAbyssCopy::init``)
WEEK_SECOND = 14400
WEEK_OFFSET = WEEK_SECOND - 86400 * 2
BASE_TIME = 5155199
#: The ``team.*`` lobby's room kind for an abyss team (``group_battle``)
TEAM_KIND = "abysscopy"

#: uuid -> the run (``AbyssCopyMem``'s memcache record)
_runs: dict[int, dict[str, Any]] = {}


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _conf(world: World, table: str, key: int) -> Any:
    row = world.table(table).get(int(key))
    if row is None:
        raise RpcError("fake", f"no {table} {key}")
    return row


def _values(arr: Any) -> list[Any]:
    """A btstore list (``{0: a, 1: b}``) in order."""
    if isinstance(arr, dict):
        return [arr[k] for k in sorted(arr)]
    return list(arr or [])


def match_level(levels: Any, key: float, default: int = 0) -> int:
    """``getMatchLevel``: the value of the last ``[threshold, value]`` reached."""
    value = default
    for pair in _values(levels):
        pair = _values(pair)
        if key < int(pair[0]):
            break
        value = int(pair[1])
    return value


# -- the player's record ----------------------------------------------------------------------------------------------
def weeks_between(check_time: int, now: int, offset: int = WEEK_SECOND) -> int:
    """``MyAbyssCopy::getWeeksBetween``"""
    week = 604800
    return int((now - BASE_TIME - offset) / week) - int((check_time - BASE_TIME - offset) / week)


def load(world: World, uid: int, now: int | None = None) -> dict[str, Any]:
    """``MyAbyssCopy``: made on first use; each new week its challenges (and bought ones) are given."""
    now = int(time.time()) if now is None else now
    db = world.database
    row = db.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        rec: dict[str, Any] = {"uid": uid, "week_buy_num": 0, "left_clg_num": 0, "left_exe_num": 0,
                               "last_enter_time": now - 86400 * 7, "cur_copy_uuid": 0, "va_abyss": {"passed": []}}
        db.insert(TABLE, rec)
    else:
        rec = dict(row)
        rec["va_abyss"] = dict(rec["va_abyss"] or {})
        rec["va_abyss"]["passed"] = [int(x) for x in _values(rec["va_abyss"].get("passed"))]
    weeks = weeks_between(int(rec["last_enter_time"]), now, WEEK_OFFSET)
    if weeks > 0:
        conf = world.table("ABYSS_USER")
        rec["week_buy_num"] = 0
        rec["left_exe_num"] = int(conf["baseExerciseNum"])
        rec["left_clg_num"] = min(int(rec["left_clg_num"]) + int(conf["baseChallengeNum"]) * weeks,
                                  int(conf["maxChallengeNum"]))
    return rec


def save(world: World, rec: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: rec[k] for k in FIELDS if k != "uid"}, [("uid", "=", rec["uid"])])


def can_enter(world: World, uid: int, copy_id: int) -> bool:
    """``MyAbyssCopy::canEnterCopy``"""
    if not switch.is_open(world, uid, SWITCH_ABYSS_COPY):
        raise RpcError("fake", "abyss copies are not open")
    conf = _conf(world, "ABYSS_COPY", copy_id)
    rec = load(world, uid)
    if int(rec["left_clg_num"]) == 0 and int(rec["left_exe_num"]) == 0:
        return False
    if int(conf["preAbyssCopyId"]) > 0 and int(conf["preAbyssCopyId"]) not in rec["va_abyss"]["passed"]:
        return False
    return not (int(conf["preArmyId"]) > 0 and not copy.is_enemy_defeated(world, uid, int(conf["preArmyId"])))


@rpc("abysscopy.getUserInfo")
def get_user_info(session: Session) -> dict[str, Any]:
    """The copies to show (those whose army is beaten) and whether they can be entered; the week's counts."""
    world, uid = session.world, _uid(session)
    rec = load(world, uid)  # not saved: the week's challenges are given each time until a run or a purchase
    copies: dict[int, int] = {}
    for copy_id, conf in world.table("ABYSS_COPY").items():
        pre_army = int(conf["preArmyId"])
        if pre_army != 0 and not copy.is_enemy_defeated(world, uid, pre_army):
            continue
        pre_copy = int(conf["preAbyssCopyId"])
        copies[int(copy_id)] = COPY_OPEN_ENTER if pre_copy == 0 or pre_copy in rec["va_abyss"]["passed"] \
            else COPY_CANT_ENTER
    return {"copyList": copies, "weekBuyNum": int(rec["week_buy_num"]), "weekClgNum": int(rec["left_clg_num"]),
            "weekExeNum": int(rec["left_exe_num"])}


@rpc("abysscopy.buyChallengeNum")
def buy_challenge_num(session: Session, num: Any) -> dict[str, Any]:
    world, uid, num = session.world, _uid(session), int(num)
    if num <= 0:
        raise RpcError("fake", "bad number")
    conf = world.table("ABYSS_USER")
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    with world.database.transaction():
        rec = load(world, uid)
        if num + int(rec["week_buy_num"]) > int(world.table("VIP")[vip]["abyss_max_buy"]):
            raise RpcError("fake", "the week's purchases are used")
        if num + int(rec["left_clg_num"]) > int(conf["maxChallengeNum"]):
            raise RpcError("fake", "too many challenges")
        need = num * int(conf["buyCostGold"])
        if not user.add_resource(world, uid, "gold_num", -need):
            raise RpcError("fake", "not enough gold")
        rec["left_clg_num"] = int(rec["left_clg_num"]) + num
        rec["week_buy_num"] = int(rec["week_buy_num"]) + num
        rec["last_enter_time"] = int(time.time())
        save(world, rec)
    return {"ret": "ok", "needGold": need, "curClgNum": int(rec["left_clg_num"])}


@rpc("abysscopy.create")
def create(session: Session, copy_id: Any, auto_start: Any = False, join_limit: Any = 0) -> str:
    """A team room of the copy led by the player (never started automatically, as rpcfw)."""
    from . import group_battle

    world, uid, copy_id = session.world, _uid(session), int(copy_id)
    if not can_enter(world, uid, copy_id):
        raise RpcError("fake", f"copy {copy_id} cannot be entered")
    if session.values.get(group_battle.SESSION_TEAM):
        return "err"  # 🧪 already leading a team
    session.values[group_battle.SESSION_TEAM] = {"room": copy_id, "autoStart": False,
                                                  "limitType": int(join_limit or 0), "kind": TEAM_KIND}
    return "ok"


@rpc("abysscopy.join")
def join(session: Session, copy_id: Any, team_id: Any) -> str:
    """No other team exists to join (``group_battle``)."""
    world, uid = session.world, _uid(session)
    if not can_enter(world, uid, int(copy_id)):
        raise RpcError("fake", "cannot enter")
    return "err"


# -- the run ----------------------------------------------------------------------------------------------------------
class _Run:
    """``AbyssCopyMem``: the run's data and this request's changes (``modifyObj`` / ``modifyUser``)."""

    def __init__(self, world: World, data: dict[str, Any]) -> None:
        self.world, self.data = world, data
        self.objs: list[dict[str, Any]] = []
        self.users: list[dict[str, Any]] = []

    @property
    def copy_id(self) -> int:
        return int(self.data["copyId"])

    @property
    def conf(self) -> Any:
        return _conf(self.world, "ABYSS_COPY", self.copy_id)

    def user(self, uid: int) -> dict[str, Any]:
        info: dict[str, Any] | None = self.data["userList"].get(uid)
        if info is None:
            raise RpcError("fake", f"{uid} is not in the copy")
        return info

    def online(self) -> list[int]:
        return [uid for uid, info in self.data["userList"].items() if info["online"]]

    def room(self, room_id: int) -> dict[str, Any]:
        room = self.data["rooms"].get(room_id)
        if room is None:
            raise RpcError("fake", f"no room {room_id}")
        if not isinstance(room, dict):
            raise RpcError("fake", f"room {room_id} is not open")
        return room

    def is_room_open(self, room_id: int) -> bool:
        if room_id not in self.data["rooms"]:
            raise RpcError("fake", f"no room {room_id} in the copy")
        return isinstance(self.data["rooms"][room_id], dict)

    def anchor(self, room_id: int, anchor_id: int) -> dict[str, Any]:
        anchor: dict[str, Any] | None = self.room(room_id)["enemyAnchors"].get(anchor_id)
        if anchor is None:
            raise RpcError("fake", f"no enemy {anchor_id} in room {room_id}")
        return anchor

    def passed(self) -> bool:
        return "cards" in self.data

    def _obj(self, op: int, room_id: int, kind: int, obj_id: int, data: Any = None, record: bool = True) -> None:
        if record:
            entry: dict[str, Any] = {"op": op, "roomId": room_id, "type": kind, "id": obj_id}
            if op != OP_DEL:
                entry["data"] = data
            self.objs.append(entry)

    def modify_users(self, uids: list[int], set_data: dict[str, Any] | None, delta: dict[str, int] | None,
                     record: bool = True) -> None:
        delta = {k: v for k, v in (delta or {}).items() if v != 0}
        if not delta and not set_data:
            return
        for uid in uids:
            info = self.user(uid)
            info.update(set_data or {})
            for key, value in delta.items():
                info[key] = info[key] + value
        if record:
            entry: dict[str, Any] = {"uidList": list(uids)}
            if set_data:
                entry["set"] = set_data
            if delta:
                entry["delt"] = delta
            self.users.append(entry)

    def modify_all(self, delta: dict[str, int], exclude: int = 0) -> None:
        self.modify_users([u for u in self.data["userList"] if u != exclude], None, delta)

    # rooms and their objects (``addRoom``, ``addTeleport``, ``addBox``...)
    def add_room(self, room_id: int) -> None:
        if self.is_room_open(room_id):
            raise RpcError("inter", f"room {room_id} is open")
        conf = _conf(self.world, "ABYSS_ROOM", room_id)
        self.data["rooms"][room_id] = {"townId": self.data["rooms"][room_id], "teleports": {}, "boxes": {},
                                       "vials": {}, "enemyAnchors": {}, "quests": {}}
        for tid in _values(conf["teleportArr"]):
            tele = _conf(self.world, "ABYSS_TELEPORT", tid)
            if not int(tele["byEnemyAnchorId"]) and not int(tele["byTriggerID"]) and not int(tele["byCleanRoomId"]):
                self.add_teleport(room_id, int(tid), False)
        for trig in _values(conf["triggerArr"]):
            if int(_conf(self.world, "ABYSS_TRIGGER", trig)["type"]) == TRIGGER_BOX:
                self.add_box(room_id, int(trig), False)
        for anchor in _values(conf["enemyAnchorArr"]):
            if int(_conf(self.world, "ABYSS_ENEMY_ANCHOR", anchor)["preShowId"]) == 0:
                self.add_enemy(room_id, int(anchor), False)

    def add_teleport(self, room_id: int, tele_id: int, record: bool = True) -> None:
        conf = _conf(self.world, "ABYSS_TELEPORT", tele_id)
        room_id = int(conf["roomId"])
        room = self.room(room_id)
        if tele_id in room["teleports"]:
            return
        room["teleports"][tele_id] = 0
        self._obj(OP_ADD, room_id, OBJ_TELEPORT, tele_id, 0, record)
        to_room = int(conf["toRoomId"])
        if not self.is_room_open(to_room):
            self.add_room(to_room)

    def add_trigger(self, room_id: int, trig_id: int) -> None:
        kind = int(_conf(self.world, "ABYSS_TRIGGER", trig_id)["type"])
        if kind == TRIGGER_BOX:
            self.add_box(room_id, trig_id)
        elif kind == TRIGGER_VIAL:
            self.add_vial(room_id, trig_id)

    def add_box(self, room_id: int, box_id: int, record: bool = True) -> None:
        conf = _conf(self.world, "ABYSS_TRIGGER", box_id)
        room_id = int(conf["roomId"])
        room = self.room(room_id)
        if box_id in room["boxes"]:
            return
        state = BOX_CAN_OPEN if not int(conf["byEnemyAnchorId"]) and not int(conf["byCleanRoomId"]) else BOX_SHOW
        room["boxes"][box_id] = {"state": state}
        self._obj(OP_ADD, room_id, OBJ_BOX, box_id, state, record)

    def add_vial(self, room_id: int, vial_id: int) -> None:
        conf = _conf(self.world, "ABYSS_TRIGGER", vial_id)
        room_id = int(conf["roomId"])  # rpcfw added a vial of another room as a box (and refused it)
        room = self.room(room_id)
        if vial_id in room["vials"]:
            return
        room["vials"][vial_id] = 0
        self._obj(OP_ADD, room_id, OBJ_VIAL, vial_id, 0)

    def add_enemy(self, room_id: int, anchor_id: int, record: bool = True) -> None:
        conf = _conf(self.world, "ABYSS_ENEMY_ANCHOR", anchor_id)
        room_id = int(conf["roomId"])
        room = self.room(room_id)
        if anchor_id in room["enemyAnchors"]:
            return
        info = {"armyId": int(random.choice(_values(conf["armyIdArr"]))), "fightNum": 0, "beatenNum": 0,
                "state": ENEMY_CAN_ATK if int(conf["preAtkId"]) == 0 else ENEMY_SHOW}
        room["enemyAnchors"][anchor_id] = info
        self._obj(OP_ADD, room_id, OBJ_ENEMY, anchor_id, dict(info), record)

    def modify_enemy(self, room_id: int, anchor_id: int, data: dict[str, Any], record: bool = True) -> None:
        self.anchor(room_id, anchor_id).update(data)
        self._obj(OP_MODIFY, room_id, OBJ_ENEMY, anchor_id, data, record)

    def modify_box(self, room_id: int, box_id: int, data: dict[str, Any]) -> None:
        if int(_conf(self.world, "ABYSS_TRIGGER", box_id)["type"]) != TRIGGER_BOX:
            return
        box = self.room(room_id)["boxes"].get(box_id)
        if box is None:
            raise RpcError("fake", f"no box {box_id} in room {room_id}")
        box.update(data)
        self._obj(OP_MODIFY, room_id, OBJ_BOX, box_id, data)

    def del_trigger(self, room_id: int, trig_id: int) -> None:
        kind = int(_conf(self.world, "ABYSS_TRIGGER", trig_id)["type"])
        key, obj = ("boxes", OBJ_BOX) if kind == TRIGGER_BOX else ("vials", OBJ_VIAL)
        if self.room(room_id)[key].pop(trig_id, None) is not None:
            self._obj(OP_DEL, room_id, obj, trig_id)

    def del_enemy(self, room_id: int, anchor_id: int) -> None:
        if self.room(room_id)["enemyAnchors"].pop(anchor_id, None) is not None:
            self._obj(OP_DEL, room_id, OBJ_ENEMY, anchor_id)

    def is_room_clean(self, room_id: int) -> bool:
        return all(a["beatenNum"] != 0 for a in self.room(room_id)["enemyAnchors"].values())

    def is_anchor_beaten(self, anchor_id: int, missing: bool = False) -> bool:
        for room in self.data["rooms"].values():
            if isinstance(room, dict) and anchor_id in room["enemyAnchors"]:
                return bool(room["enemyAnchors"][anchor_id]["beatenNum"] > 0)
        return missing


def _start_run(world: World, copy_id: int, uids: list[int]) -> int:
    """``AbyssCopy::start`` / ``AbyssCopyMem::initCopyData``: the run, its first rooms, each player's record."""
    conf = _conf(world, "ABYSS_COPY", copy_id)
    rooms = [int(r) for r in _values(conf["roomIdArr"])]
    uuid = world.database.next_id("abyss_id")
    data: dict[str, Any] = {"uuid": uuid, "copyId": copy_id, "startTime": int(time.time()), "creator": uids[0],
                            "score": 0, "userList": {}, "rooms": {}}
    run = _Run(world, data)
    for room_id in rooms:
        data["rooms"][room_id] = world.database.next_id("abyss_id")  # the room's town
    for room_id in rooms:
        if int(_conf(world, "ABYSS_ROOM", room_id)["preRoomId"]) == 0:
            run.add_room(room_id)
    fights, energies = conf["baseFightNumArr"], conf["baseEnergyArr"]
    if len(uids) not in fights or len(uids) not in energies:
        raise RpcError("fake", f"no configuration for {len(uids)} players")
    for uid in uids:
        rec = load(world, uid)
        data["userList"][uid] = {"online": False, "isExe": int(rec["left_clg_num"]) <= 0, "visiCount": 0,
                                 "canBtTime": 0, "fightNum": int(fights[len(uids)]),
                                 "energy": int(energies[len(uids)]), "atkAdd": 0, "defAdd": 0}
        rec.update(cur_copy_uuid=uuid, last_enter_time=int(time.time()))
        save(world, rec)
    _runs[uuid] = data
    return uuid


def team_start(session: Session, team: dict[str, Any]) -> str:
    """``team.start`` of an abyss team: the run starts and the players are told to come in."""
    world, uid = session.world, _uid(session)
    with world.database.transaction():
        uuid = _start_run(world, int(team["room"]), [uid])
    session.values[SESSION_COPY_UUID] = uuid
    city._send(session, session, PUSH_START, [])
    return "ok"


def _run(session: Session) -> _Run:
    """``AbyssCopyMem::getInstance`` (``MyAbyssCopy::getCopyUUID``)."""
    uuid = session.values.get(SESSION_COPY_UUID) or load(session.world, _uid(session))["cur_copy_uuid"]
    data = _runs.get(int(uuid or 0))
    if data is None or int(data["copyId"]) <= 0:
        raise RpcError("fake", "not in an abyss copy")
    return _Run(session.world, data)


def _current_room(session: Session, run: _Run) -> int:
    """``getCurRoom``: the room whose town the player stands in."""
    town = city.current_town(session)
    for room_id, room in run.data["rooms"].items():
        if isinstance(room, dict) and room["townId"] == town:
            return int(room_id)
    raise RpcError("fake", "not in the abyss copy")


def _broadcast(session: Session, run: _Run, name: str, msg: Any, exclude: int = 0) -> None:
    if not msg:
        return
    for uid in run.online():
        target = session.world.session_of(uid)
        if uid != exclude and target is not None:
            city._send(session, target, name, msg)


def _push_changes(session: Session, run: _Run, cause: dict[str, Any] | None, objects: bool = True) -> None:
    extra = {"cause": cause} if cause else {}
    if objects:
        _broadcast(session, run, PUSH_OBJ, {"data": run.objs, **extra})
    _broadcast(session, run, PUSH_USER, {"data": run.users, **extra})


def _user_in_copy(session: Session, run: _Run) -> None:
    """``userInCopy``: the first room entered marks the player in the copy (seen by everybody there)."""
    uid = _uid(session)
    if run.user(uid)["online"]:
        return
    run.modify_users([uid], {"online": True, "visiCount": session.values.get("global.visibleCount")}, None, False)
    if SESSION_COPY_UUID not in session.values or _on_close not in session.on_close:
        session.on_close.append(_on_close)
    session.values[SESSION_COPY_UUID] = run.data["uuid"]
    session.values["global.visibleCount"] = 10000


@rpc("abysscopy.enterRoom")
def enter_room(session: Session, room_id: Any, x: Any, y: Any) -> dict[str, Any]:
    """Into a room's town; the room's objects (the enemies without their hp)."""
    run = _run(session)
    _user_in_copy(session, run)
    room = run.room(int(room_id))
    if city.current_town(session):
        city.leave(session)
    city._join(session, int(room["townId"]), int(x), int(y))
    return {**room, "enemyAnchors": {k: {kk: vv for kk, vv in v.items() if kk != "hpArr"}
                                     for k, v in room["enemyAnchors"].items()}}


@rpc("abysscopy.leaveRoom")
def leave_room(session: Session) -> None:
    city.leave(session)


@rpc("abysscopy.leave")
def leave(session: Session) -> None:
    """Out of the copy (the client then goes back to its town)."""
    run = _run(session)
    _leave_copy(session, run)
    city.leave(session)
    session.values.pop(SESSION_COPY_UUID, None)
    visible = run.data["userList"].get(_uid(session), {}).get("visiCount")
    if visible is None:
        session.values.pop("global.visibleCount", None)
    else:
        session.values["global.visibleCount"] = visible


def _leave_copy(session: Session, run: _Run) -> None:
    """``userLeaveCopy``: a turned card is taken first (🧪 rpcfw did so only on logging off); the run ends with its
    last player."""
    world, uid = session.world, _uid(session)
    _take_a_card(session, run)
    rec = load(world, uid)
    rec["cur_copy_uuid"] = 0
    save(world, rec)
    run.modify_users([uid], {"online": False}, None)
    if not run.online():
        _runs.pop(int(run.data["uuid"]), None)
    _broadcast(session, run, PUSH_USER, {"data": run.users})


def _on_close(session: Session) -> None:
    """``userLogoff``"""
    try:
        run = _run(session)
        with session.world.database.transaction():
            _leave_copy(session, run)
    except RpcError:
        pass


@rpc("abysscopy.getAllUser")
def get_all_user(session: Session) -> dict[int, dict[str, Any]]:
    run = _run(session)
    world = session.world
    from . import hero

    out: dict[int, dict[str, Any]] = {}
    for uid, info in run.data["userList"].items():
        fields = user.get_fields(world, uid, ["uname", "master_hid"])
        master = hero.get_heroes(world, [fields["master_hid"]], ["htid"]).get(fields["master_hid"], {})
        out[uid] = {"uname": fields["uname"], "level": user.master_level(world, uid),
                    "htid": int(master.get("htid") or 0), "fightNum": info["fightNum"], "energy": info["energy"],
                    "canBtTime": info["canBtTime"], "isExe": info["isExe"]}
        if uid == run.data["creator"]:
            out[uid]["captain"] = True
    return out


# -- triggers, questions, enemies -------------------------------------------------------------------------------------
@rpc("abysscopy.onTrigger")
def on_trigger(session: Session, trigger_id: Any) -> dict[str, Any]:
    """A box or a vial."""
    world, uid, trig_id = session.world, _uid(session), int(trigger_id)
    if trig_id <= 0:
        raise RpcError("fake", "bad trigger")
    conf = _conf(world, "ABYSS_TRIGGER", trig_id)
    run = _run(session)
    if run.passed():
        raise RpcError("fake", "the copy is passed")
    room_id = _current_room(session, run)
    room = run.room(room_id)
    kind = int(conf["type"])
    modify: dict[str, Any] = {}
    if kind == TRIGGER_BOX:
        obj_type, box = OBJ_BOX, room["boxes"].get(trig_id)
        if box is None:
            raise RpcError("fake", f"no box {trig_id}")
        if box["state"] != BOX_CAN_OPEN:
            raise RpcError("fake", f"box {trig_id} cannot be opened")
        if not int(conf["delAfter"]):
            modify["state"] = BOX_OPENED
    elif kind == TRIGGER_VIAL:
        obj_type = OBJ_VIAL
        if trig_id not in room["vials"]:
            raise RpcError("fake", f"no vial {trig_id}")
    else:
        obj_type = OBJ_TRIGGER
    ret: dict[str, Any] = {"ret": "ok"}
    use = int(conf["useType"])
    with world.database.transaction():
        if use == USE_ADD_NEW:
            run.add_trigger(room_id, int(conf["newTriggerId"]))
        elif use in (USE_RECOVER, USE_GAIN):
            delta = {"energy": int(conf["addEnergy"]), "fightNum": int(conf["addFightNum"])} if use == USE_RECOVER \
                else {"atkAdd": int(conf["addAtkRatio"]), "defAdd": int(conf["addDefRatio"])}
            if int(conf["addAll"]):
                run.modify_all(delta)
            else:  # 🧪 rpcfw passed the uid where a list was wanted, so the player got nothing
                run.modify_users([uid], None, delta)
        elif use == USE_QUESTION:
            if random.randint(1, COEF_BASE) <= int(conf["questionProb"]):
                quest = random.choice(sorted(world.table("ABYSS_QUESTION")))
                room["quests"][trig_id] = int(quest)
                ret["questId"] = int(quest)
        elif use == USE_BATTLE:
            if random.randint(0, COEF_BASE) <= int(conf["battleProb"]):
                fought = _attack_army(session, run, room_id, 0, int(conf["armyId"]))
                if fought["ret"] != "ok":
                    return {"ret": "btf", "bt": fought["ret"]}
                ret["btStr"] = fought["btStr"]
        elif use == USE_PUZZLE:
            raise RpcError("inter", "puzzles are not supported")
        if modify:
            run.modify_box(room_id, trig_id, modify)
        if int(conf["delAfter"]):
            run.del_trigger(room_id, trig_id)
        if int(conf["openTeleport"]) > 0:
            run.add_teleport(room_id, int(conf["openTeleport"]))
        _add_score(run, room_id, 0, trig_id)
    _push_changes(session, run, {"uid": uid, "objId": trig_id, "objType": obj_type})
    return ret


@rpc("abysscopy.onQuestion")
def on_question(session: Session, trigger_id: Any, answer: Any) -> dict[str, Any]:
    """The answer to a box's question: its reward for everybody, or a fight (whose loss gives the reward)."""
    world, uid, trig_id, answer = session.world, _uid(session), int(trigger_id), int(answer)
    if trig_id <= 0 or answer <= 0:
        raise RpcError("fake", "bad answer")
    if int(_conf(world, "ABYSS_TRIGGER", trig_id)["useType"]) != USE_QUESTION:
        raise RpcError("fake", f"{trig_id} asks no question")
    run = _run(session)
    if run.passed():
        raise RpcError("fake", "the copy is passed")
    room_id = _current_room(session, run)
    room = run.room(room_id)
    if trig_id not in room["quests"]:
        raise RpcError("fake", f"no question at {trig_id}")
    quest = _conf(world, "ABYSS_QUESTION", room["quests"][trig_id])
    ret: dict[str, Any] = {"ret": "ok"}
    reward = True
    with world.database.transaction():
        army = int((quest["armyIdArr"] or {}).get(answer, 0))
        if int(quest["type"]) == QUESTION_BATTLE and army > 0:
            fought = _attack_army(session, run, room_id, 0, army)
            if fought["ret"] != "ok":
                return {"ret": "btf", "bt": fought["ret"]}
            ret["btStr"] = fought["btStr"]
            reward = not fought["isWin"]
        if reward:
            delta: dict[str, int] = {}
            for pair in _values((quest["rewardArr"] or {}).get(answer)):
                kind, value = (int(v) for v in _values(pair))
                if kind == REWARD_FIGHT_NUM:
                    delta["fightNum"] = value
                elif kind == REWARD_ENERGY:
                    delta["energy"] = value
                elif kind == REWARD_BATTLE_GAIN:
                    delta.update(atkAdd=value, defAdd=value)
            if delta:
                run.modify_all(delta)
        room["quests"].pop(trig_id, None)
    _push_changes(session, run, {"uid": uid, "objId": trig_id, "objType": OBJ_BOX}, objects=False)
    return ret


@rpc("abysscopy.onArmy")
def on_army(session: Session, anchor_id: Any, npc_team_id: Any = None, hero_list: Any = None) -> dict[str, Any]:
    """Attack an enemy; beating it may open teleports, show or free other enemies, open boxes, pass the copy."""
    world, uid, anchor_id = session.world, _uid(session), int(anchor_id)
    run = _run(session)
    if run.passed():
        raise RpcError("fake", "the copy is passed")
    room_id = _current_room(session, run)
    anchor = run.anchor(room_id, anchor_id)
    if anchor["state"] != ENEMY_CAN_ATK:
        raise RpcError("fake", f"enemy {anchor_id} cannot be attacked")
    army = _conf(world, "ABYSS_ARMY", anchor["armyId"])
    skip = int(army["winByManyAtk"]) > 0 and anchor["fightNum"] >= int(army["winByManyAtk"])
    with world.database.transaction():
        fought = _attack_army(session, run, room_id, anchor_id, int(anchor["armyId"]), skip)
        if fought["ret"] != "ok":
            return fought
        if fought["isWin"]:
            _add_score(run, room_id, anchor_id, 0)
        _after_fight(run, room_id, anchor_id, fought["isWin"])
        if fought["isWin"]:
            _check_clean_room(run, room_id)
            _check_pass(session, run, anchor_id)
    _push_changes(session, run, {"uid": uid, "objId": anchor_id, "objType": OBJ_ENEMY})
    return {"ret": "ok", "btStr": fought["btStr"]}


def _attack_army(session: Session, run: _Run, room_id: int, anchor_id: int, army_id: int,
                 skip: bool = False) -> dict[str, Any]:
    """``doAttackArmy``: the fight wait and fights left checked (energy is not: rpcfw had it commented out)."""
    uid = _uid(session)
    info = run.user(uid)
    army = _conf(run.world, "ABYSS_ARMY", army_id)
    if time.time() < info["canBtTime"]:
        return {"ret": "cd"}
    if info["fightNum"] < int(army["costFightNum"]):
        return {"ret": "fightNum"}
    won, client, brid = True, "", 0
    if not skip:
        won, client, brid = _battle(session, run, room_id, anchor_id, army_id)
    if won and (int(army["defeatEnergy"]) > 0 or int(army["defeatFightNum"]) > 0):
        delta = {"fightNum": int(army["defeatFightNum"]), "energy": int(army["defeatEnergy"])}
        run.modify_all(delta, 0 if int(army["addAll"]) else uid)
    run.modify_users([uid], {"canBtTime": int(time.time()) + int(army["fightCd"])},
                     {"fightNum": -int(army["costFightNum"]), "energy": -min(int(army["costEnergy"]), info["energy"])})
    result: dict[str, Any] = {"uid": uid, "army": army_id, "brid": brid, "isWin": won}
    if anchor_id > 0:
        result["anchor"] = anchor_id
    _broadcast(session, run, PUSH_BATTLE, result)
    return {"ret": "ok", "isWin": won, "brid": brid, "btStr": client}


def _battle(session: Session, run: _Run, room_id: int, anchor_id: int, army_id: int) -> tuple[bool, Any, int]:
    """``doBattle``: the formation at full hp, its attack lowered by low energy and raised by the run's bonuses; a
    boss keeps the hp of earlier fights."""
    from ..battle import creature
    from ..battle.hero import user_formation

    world, uid = run.world, _uid(session)
    army = _conf(world, "ABYSS_ARMY", army_id)
    team_id = int(army["monsterTeamId"])
    team = _conf(world, "TEAM", team_id)
    info = run.user(uid)
    weaken = match_level(run.conf["energBattleForceArr"], info["energy"], COEF_BASE)
    mine = creature.formation_info(list(user_formation(world, uid)))
    for hero_info in mine.values():
        hero_info["absoluteAttackRatio"] = info["atkAdd"] - weaken
        hero_info["absoluteDefendRatio"] = info["defAdd"]
    strength = int(world.table("ABYSS_USER")["difficultyArr"].get(len(run.data["userList"]), COEF_BASE)) - COEF_BASE
    enemies = creature.formation_info(creature.boss_formation(world.store, team_id))
    for enemy in enemies.values():
        enemy["absoluteAttackRatio"] = enemy["absoluteDefendRatio"] = strength
    if room_id > 0 and anchor_id > 0 and "hpArr" in run.anchor(room_id, anchor_id):
        hp = run.anchor(room_id, anchor_id)["hpArr"]
        enemies = {pos: {**e, "currHp": hp[e["hid"]]} for pos, e in enemies.items() if e["hid"] in hp}
        if not enemies:
            raise RpcError("inter", "every enemy is down")
    fields = user.get_fields(world, uid, ["uname", "cur_formation"])
    end: dict[str, Any] = {}
    if int(army["battleRound"]) > 0:
        end["attackRound"] = int(army["battleRound"])
    if int(army["defendRound"]) > 0:
        end["defendRound"] = int(army["defendRound"])
    if int(army["monsterId"]) > 0:
        end["team2"] = [[int(army["monsterId"]), int(army["monsterHp"])]]

    def callback(server: dict[str, Any]) -> dict[str, int]:
        """``battleCallback``: what the fight cost (and, with others in the team, what it gave)."""
        out = {"fightNum": int(army["costFightNum"]), "energy": int(army["costEnergy"])}
        won = battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]
        if won and len(run.data["userList"]) > 1:
            if int(army["defeatFightNum"]) > 0:
                out["defeatFightNum"] = int(army["defeatFightNum"])
            if int(army["defeatEnergy"]) > 0 or int(army["defeatFightNum"]) > 0:
                out["defeatEnergy"] = int(army["defeatEnergy"])
        return out

    result = battle.do_hero(
        world, {"name": fields["uname"], "level": user.master_level(world, uid), "isPlayer": True, "flag": 0,
                "formation": int(fields["cur_formation"]), "uid": uid, "arrHero": mine},
        {"name": army["name"], "level": int(army["level"]), "isPlayer": False, "flag": 0,
         "formation": int(team["fid"]), "uid": army_id, "arrHero": enemies},
        int(army["battleType"]), callback, end,
        extra={"bgid": int(army["battleBgId"]), "musicId": int(army["battleMusicId"]), "type": BATTLE_TYPE})
    server = result["server"]
    if room_id > 0 and anchor_id > 0:
        run.modify_enemy(room_id, anchor_id, {"hpArr": {int(h["hid"]): h["hp"] for h in server["team2"]
                                                        if h["hp"] > 0}}, False)
    return (battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"], result["client"],
            int(server["brid"]))


def _after_fight(run: _Run, room_id: int, anchor_id: int, won: bool) -> None:
    """``refreshRoomAfterFight``"""
    conf = _conf(run.world, "ABYSS_ENEMY_ANCHOR", anchor_id)
    anchor = run.anchor(room_id, anchor_id)
    for pair in _values(conf["newEnemyAftManyAtkArr"]):
        times, new_anchor = (int(v) for v in _values(pair))
        if anchor["fightNum"] == times:
            run.add_enemy(room_id, new_anchor)
    if not won:
        run.modify_enemy(room_id, anchor_id, {"fightNum": anchor["fightNum"] + 1})
        return
    for tele in _values(conf["actTeleportIdArr"]):
        run.add_teleport(room_id, int(tele))
    if int(conf["metamorphosis"]) > 0:
        run.add_enemy(room_id, int(conf["metamorphosis"]))
    for shown in _values(conf["nexShowIdArr"]):
        run.add_enemy(room_id, int(shown))
    for freed in _values(conf["nexAtkIdArr"]):
        if int(freed) not in run.room(room_id)["enemyAnchors"]:
            raise RpcError("config", f"enemy {freed} freed by {anchor_id} is not there")
        run.modify_enemy(room_id, int(freed), {"state": ENEMY_CAN_ATK})
    if int(conf["delAfterBeaten"]):
        run.del_enemy(room_id, anchor_id)
    else:
        run.modify_enemy(room_id, anchor_id, {"fightNum": anchor["fightNum"] + 1,
                                               "beatenNum": anchor["beatenNum"] + 1})
    for trig in _values(conf["actTriggerIdArr"]):
        run.modify_box(room_id, int(trig), {"state": BOX_CAN_OPEN})


def _add_score(run: _Run, room_id: int, anchor_id: int, trig_id: int) -> None:
    """``checkAddScore`` (no copy has such events in the data)."""
    conf = run.conf
    score = 0
    if anchor_id > 0:
        score += int((conf["scoreEventEnemy"] or {}).get(anchor_id, 0))
    if trig_id > 0:
        score += int((conf["scoreEventBox"] or {}).get(trig_id, 0))
    run.data["score"] += score


def _check_clean_room(run: _Run, room_id: int) -> None:
    """``checkCleanRoom``: every enemy of the room beaten opens its teleports and boxes."""
    if not run.is_room_clean(room_id):
        return
    conf = _conf(run.world, "ABYSS_ROOM", room_id)
    for tele in _values(conf["actTeleportIdArr"]):
        run.add_teleport(room_id, int(tele))
    for trig in _values(conf["actTriggerIdArr"]):
        run.modify_box(room_id, int(trig), {"state": BOX_CAN_OPEN})


def _check_pass(session: Session, run: _Run, anchor_id: int) -> bool:
    """``checkPassCopy``: the boss (``pByEnemyAcId``) and / or the hidden bosses beaten."""
    if run.passed():
        return True
    conf = run.conf
    boss, hidden = int(conf["pByEnemyAcId"]), [int(x) for x in _values(conf["pByHideEnemyAcIdArr"])]
    if anchor_id != boss and anchor_id not in hidden:
        return False
    is_and = int(conf["passType"]) == PASS_AND
    passed = False
    if boss > 0:
        ok = anchor_id == boss or run.is_anchor_beaten(boss)
        if not ok and is_and:
            return False
        passed = ok and not is_and
    if not passed and hidden:
        ok = all(run.is_anchor_beaten(h, True) for h in hidden)
        if not ok and is_and:
            return False
        passed = ok and not is_and
    if passed:
        _pass(session, run)
    return passed


def _pass(session: Session, run: _Run) -> None:
    """``passCopy``: the score from what is left; each player there (not practising) is rewarded."""
    conf = run.conf
    there = [(uid, info) for uid, info in run.data["userList"].items() if info["online"]]
    score = int(conf["baseScore"])
    score += match_level(conf["scoreFightNumArr"], sum(i["fightNum"] for _u, i in there))
    score += match_level(conf["scoreEnergyArr"], sum(i["energy"] for _u, i in there))
    run.data["score"] += score
    for uid, info in there:
        if not info["isExe"]:
            _pass_reward(session, run.copy_id, uid, int(run.data["score"]))
    run.data["cards"] = {}
    _broadcast(session, run, PUSH_PASSED, {"score": run.data["score"]})


def _pass_reward(session: Session, copy_id: int, uid: int, score: int) -> None:
    """``passCopyReward``: belly and experience raised by the score (``scoreAddArr``), the items, a challenge used."""
    world = session.world
    conf = _conf(world, "ABYSS_COPY", copy_id)
    ratio = 1 + match_level(conf["scoreAddArr"], score) / COEF_BASE
    belly, experience = int(int(conf["rewardBelly"]) * ratio), int(int(conf["rewardExperience"]) * ratio)
    if belly > 0:
        user.add_resource(world, uid, "belly_num", belly)
    if experience > 0:
        user.add_resource(world, uid, "experience_num", experience)
    target = world.session_of(uid)
    items = _pairs(conf["rewardItemArr"])
    if items:
        b = bag.Bag(world, uid)
        for template_id, num in items.items():
            b.add_by_template(template_id, num, True)
        if target is not None:
            city._send(session, target, "re.bag.bagInfo", [b.update()])
    fields = user.get_fields(world, uid, ["belly_num", "experience_num"])
    if target is not None:
        city._send(session, target, "re.user.updateUser", {k: int(v) for k, v in fields.items()})
    rec = load(world, uid)
    if int(rec["left_clg_num"]) > 0:
        rec["left_clg_num"] = int(rec["left_clg_num"]) - 1
    elif int(rec["left_exe_num"]) > 0:
        rec["left_exe_num"] = int(rec["left_exe_num"]) - 1
    if copy_id not in rec["va_abyss"]["passed"]:
        rec["va_abyss"]["passed"].append(copy_id)
    save(world, rec)


def _pairs(arr: Any) -> dict[int, int]:
    """``Util::arrayIndexCol(arr, 0, 1)``: ``[[template, num], ...]`` as ``{template: num}``."""
    out: dict[int, int] = {}
    for pair in _values(arr):
        values = _values(pair)
        out[int(values[0])] = int(values[1])
    return out


# -- cards ------------------------------------------------------------------------------------------------------------
def _card_view(cards: dict[int, dict[str, Any]], mine: bool) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for index, (card_id, value) in enumerate(cards.items(), start=1):
        if not mine and not value["index"]:
            continue
        entry: dict[str, Any] = {"cardId": card_id}
        if "drop" in value:
            entry["drop"] = value["drop"]
        out[index if mine else value["index"]] = entry
    return out


@rpc("abysscopy.dealCard")
def deal_card(session: Session) -> dict[int, Any]:
    """Five cards of the copy (a jewelry one by chance, by the score), once; the others' turned cards."""
    world, uid = session.world, _uid(session)
    run = _run(session)
    if not run.passed():
        raise RpcError("fake", "the copy is not passed")
    if run.user(uid)["isExe"]:
        raise RpcError("fake", "practice runs have no cards")
    if uid in run.data["cards"]:
        raise RpcError("fake", "cards already dealt")
    conf, all_cards = run.conf, world.table("ABYSS_CARD")
    ids: list[int] = []
    weights = (conf["dropJewelryWeightArr"] or {}).get(len(run.data["userList"]), {})
    if random.randint(1, COEF_BASE) <= match_level(weights, run.data["score"]):
        jewels = {int(c): all_cards[int(c)] for c in _values(conf["dropJewelryArr"])}
        ids += item.weighted_sample(jewels, 1, replace=False, weight="chooseWeight")
    normal = {int(c): all_cards[int(c)] for c in _values(conf["dropNormArr"])}
    ids += item.weighted_sample(normal, CARD_NUM - len(ids), replace=False, weight="chooseWeight")
    cards: dict[int, dict[str, Any]] = {}
    for card_id in ids:
        cards[card_id] = {"index": 0}
        drop_id = int(all_cards[card_id]["dropId"])
        if drop_id > 0:
            dropped = dict(bag.drop_templates(world, drop_id))
            if dropped:
                cards[card_id]["drop"] = dropped
    run.data["cards"][uid] = cards
    out: dict[int, Any] = {uid: _card_view(cards, True)}
    for other, theirs in run.data["cards"].items():
        if other != uid:
            out[other] = _card_view(theirs, False)
    return out


@rpc("abysscopy.flopCard")
def flop_card(session: Session, index: Any) -> dict[str, Any]:
    """Turn a card at place ``index`` (1-5): one of those left, by ``flopWeight``; from the second on for gold."""
    world, uid, index = session.world, _uid(session), int(index)
    if not 0 < index <= CARD_NUM:
        raise RpcError("fake", f"bad place {index}")
    run = _run(session)
    if not run.passed():
        raise RpcError("fake", "the copy is not passed")
    cards = run.data["cards"].get(uid)
    if not cards:
        raise RpcError("fake", "no cards")
    if any(v["index"] == index for v in cards.values()):
        raise RpcError("fake", f"place {index} is turned")
    left = [c for c, v in cards.items() if v["index"] == 0]
    if not left:
        raise RpcError("inter", "every card is turned")
    all_cards = world.table("ABYSS_CARD")
    card_id = item.weighted_sample({c: all_cards[c] for c in left}, 1, replace=False, weight="flopWeight")[0]
    ret: dict[str, Any] = {"ret": "ok", "gold": 0, "cardId": card_id}
    turned = len(cards) - len(left)
    if turned > 0:
        need = int(world.table("ABYSS_USER")["cardCostGoldArr"][turned - 1])
        if not user.add_resource(world, uid, "gold_num", -need):
            raise RpcError("fake", "not enough gold")
        ret["gold"] = need
    cards[card_id]["index"] = index
    msg: dict[str, Any] = {"uid": uid, "index": index, "cardId": card_id}
    if cards[card_id].get("drop"):
        msg["drop"] = ret["drop"] = cards[card_id]["drop"]
    _broadcast(session, run, PUSH_FLOP, msg, uid)
    return ret


@rpc("abysscopy.rewardCard")
def reward_card(session: Session, index: Any) -> dict[str, Any]:
    """Take the turned card at ``index``: its belly, experience, stones and items."""
    index = int(index)
    if not 0 < index <= CARD_NUM:
        raise RpcError("fake", f"bad place {index}")
    run = _run(session)
    if not run.passed():
        raise RpcError("fake", "the copy is not passed")
    return _reward(session, run, index)


def _reward(session: Session, run: _Run, index: int) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    cards = run.data["cards"].get(uid)
    if not cards:
        raise RpcError("fake", "already rewarded or not dealt")
    card_id = next((c for c, v in cards.items() if v["index"] == index), 0)
    if not card_id:
        raise RpcError("fake", f"place {index} is not turned")
    conf = world.table("ABYSS_CARD")[card_id]
    ret: dict[str, Any] = {}
    with world.database.transaction():
        if int(conf["belly"]) > 0:
            user.add_resource(world, uid, "belly_num", int(conf["belly"]))
        if int(conf["experience"]) > 0:
            user.add_resource(world, uid, "experience_num", int(conf["experience"]))
        if int(conf["elementStone"]) or int(conf["energyStone"]):
            jewelry.add_stones(world, uid, energy=int(conf["energyStone"]), element=int(conf["elementStone"]))
        templates = _pairs(conf["normItemArr"])
        for template_id, num in (cards[card_id].get("drop") or {}).items():
            templates[int(template_id)] = templates.get(int(template_id), 0) + int(num)
        if templates:
            b = bag.Bag(world, uid)
            b.add_items(item.add_many(world, templates, uid), True)
            ret["grid"] = b.update()
    run.data["cards"][uid] = {}
    _broadcast(session, run, PUSH_REWARD, {"uid": uid, "index": index}, uid)
    return ret


def _take_a_card(session: Session, run: _Run) -> None:
    """``userLogoff``: dealt cards not taken: a turned one at random, else any."""
    uid = _uid(session)
    cards = run.data.get("cards", {}).get(uid)
    if not cards:
        return
    turned = [c for c, v in cards.items() if v["index"] > 0]
    if turned:
        index = cards[random.choice(turned)]["index"]
    else:
        index = 1
        while any(v["index"] == index for v in cards.values()):
            index += 1
        cards[random.choice(list(cards))]["index"] = index
    _reward(session, run, index)


@rpc("abysscopy.chat")
def chat(session: Session, msg: Any) -> None:
    from . import chat as chat_module

    run = _run(session)
    uid = _uid(session)
    _broadcast(session, run, PUSH_CHAT, {"sender": uid, "msg": chat_module.filter_message(session.world, msg),
                                         "time": int(time.time())}, uid)


@rpc("abysscopy.getDirectlyPassInfo")
def get_directly_pass_info(session: Session) -> str:
    _uid(session)
    return "ok"
