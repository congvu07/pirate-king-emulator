"""Sea souls (``rpcfw/module/seasoul``, ``t_seasoul``); switch 56.

Sea soul points (10,000 at first; 100 per compose of 3 silver, green and purple stones, a missing stone 100 gold; and
from ``use_sea_soul`` items) open starfishes in order (``STAR_FISH`` column 5 each). Ten starfishes finish a palace,
ten palaces a big palace (``PALACE_BIG``); finishing the tenth palace teaches the main character the palace's normal or
rage skill for its job. The next big palace opens at its level, or earlier for item 120034. As in rpcfw, the
starfish and palace stats are left to the client (the server never added them to battle).

🧪 Changed from rpcfw, which checked nothing: opening needs the points and a starfish / palace of the current big
palace; the next big palace needs the current one finished and must exist; a compose is refused without the gold
before any stone is taken (rpcfw took the stones first). rpcfw only noticed a finished palace when the starfish asked
for was its last; here every tenth starfish finishes its palace."""

from __future__ import annotations

from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import bag, hero, switch, task, user

TABLE = "t_seasoul"
SWITCH_SEA_SOUL = 56
OPERATE_SEASOUL_COMPOSE = 53
STONES = (120031, 120032, 120033)
NEED_STONE, NEED_GOLD, TOP = 3, 100, 100
START_POINTS = 10000
EARLY_ITEM = 120034
PER_PALACE = 10


def _uid(session: Session) -> int:
    if session.uid is None or not switch.is_open(session.world, session.uid, SWITCH_SEA_SOUL):
        raise RpcError("fake", "sea souls are not open")
    return session.uid


def _ints(value: Any) -> list[int]:
    return [int(v) for v in (value.values() if isinstance(value, dict) else value or [])]


def load(world: World, uid: int) -> dict[str, Any]:
    row = world.database.select_one(TABLE, ["seasoul_num", "va_seasoul"], [("uid", "=", uid)])
    if row is None:
        row = {"seasoul_num": START_POINTS,
               "va_seasoul": {"curPalaceBigs": [1], "finishedPalaces": [], "finishedStarfishes": []}}
        world.database.insert(TABLE, {"uid": uid, **row})
    va = dict(row["va_seasoul"] or {})
    return {"uid": uid, "seasoul_num": int(row["seasoul_num"]),
            "va_seasoul": {k: _ints(va.get(k)) for k in ("curPalaceBigs", "finishedPalaces", "finishedStarfishes")}}


def _save(world: World, info: dict[str, Any]) -> None:
    world.database.update(TABLE, {"seasoul_num": info["seasoul_num"], "va_seasoul": info["va_seasoul"]},
                          [("uid", "=", info["uid"])])


def add_points(world: World, uid: int, num: int) -> None:
    """``SeaSoulLogic::addStone`` (``use_sea_soul`` items)."""
    info = load(world, uid)
    info["seasoul_num"] += int(num)
    _save(world, info)


@rpc("seasoul.getInfo")
def get_info(session: Session) -> dict[str, Any]:
    info = load(session.world, _uid(session))
    return {"curSeasoul": info["seasoul_num"], **info["va_seasoul"]}


@rpc("seasoul.composeSeasoul")
def compose_seasoul(session: Session, times: Any) -> dict[str, Any]:
    world, uid, times = session.world, _uid(session), int(times)
    if times <= 0:
        raise RpcError("fake", "bad number")
    the_bag = bag.Bag(world, uid)
    need = NEED_STONE * times
    have = {s: min(the_bag.item_num_by_template(s), need) for s in STONES}
    gold = sum(need - n for n in have.values()) * NEED_GOLD
    if gold and not user.add_resource(world, uid, "gold_num", -gold):
        return {"ret": 0}
    for stone, num in have.items():
        if num and not the_bag.delete_by_template(stone, num):
            raise RpcError("fake", "stones missing")
    add_points(world, uid, TOP * times)
    task.notify_operate(world, uid, OPERATE_SEASOUL_COMPOSE)
    return {"ret": 1, "addnum": TOP * times, "item": the_bag.update()}


def _open_until(world: World, uid: int, done: Any) -> dict[str, Any]:
    """Open starfishes in order through the current big palace until ``done(va)`` holds; pay and learn skills."""
    info = load(world, uid)
    va = info["va_seasoul"]
    big = world.table("PALACE_BIG").get(va["curPalaceBigs"][-1])
    if big is None:
        raise RpcError("fake", "no big palace")
    cost = 0
    for palace_id in _ints(big["seapalaceId"]):
        if palace_id in va["finishedPalaces"]:
            continue
        palace = world.table("PALACE")[palace_id]
        for star_id in _ints(palace["starfishId"]):
            if star_id in va["finishedStarfishes"]:
                continue
            cost += int(world.table("STAR_FISH")[star_id][5])
            va["finishedStarfishes"].append(star_id)
            if len(va["finishedStarfishes"]) == PER_PALACE:
                va["finishedPalaces"].append(palace_id)
                va["finishedStarfishes"] = []
                if len(va["finishedPalaces"]) == PER_PALACE:
                    _learn(world, uid, palace)
            if done(va, star_id, palace_id):
                if cost > info["seasoul_num"]:
                    raise RpcError("fake", "not enough sea soul points")
                info["seasoul_num"] -= cost
                _save(world, info)
                return {"ret": 1, **va}
    raise RpcError("fake", "not in the current big palace")


def _learn(world: World, uid: int, palace: Any) -> None:
    master = hero.master_row(world, uid)
    htid = int(master["htid"])
    learned = master["va_hero"].setdefault("master", {})
    for column, key in (("normalSkill", "learned_normal_skills"), ("angerSkill", "learned_rage_skills")):
        skill = (palace.get(column) or {}).get(htid)
        if skill and int(skill) not in [int(s) for s in learned.get(key, [])]:
            learned[key] = [*[int(s) for s in learned.get(key, [])], int(skill)]
    hero.save(world, master)


@rpc("seasoul.openMultiStarfish")
def open_multi_starfish(session: Session, sid: Any) -> dict[str, Any]:
    """Open every starfish up to ``sid``."""
    world, uid, sid = session.world, _uid(session), int(sid)
    return _open_until(world, uid, lambda va, star, palace: star == sid)


@rpc("seasoul.openMultiPalace")
def open_multi_palace(session: Session, pid: Any) -> dict[str, Any]:
    """Open every starfish up to the end of palace ``pid``."""
    world, uid, pid = session.world, _uid(session), int(pid)
    return _open_until(world, uid, lambda va, star, palace: pid in va["finishedPalaces"])


@rpc("seasoul.openPalaceBig")
def open_palace_big(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    va = info["va_seasoul"]
    nxt = va["curPalaceBigs"][-1] + 1
    big = world.table("PALACE_BIG").get(nxt)
    if big is None or len(va["finishedPalaces"]) < PER_PALACE:
        raise RpcError("fake", "the big palace is not finished, or none is left")
    result: dict[str, Any] = {}
    if user.master_level(world, uid) < int(big["level"]):
        the_bag = bag.Bag(world, uid)
        if not the_bag.delete_by_template(EARLY_ITEM, 1):
            return {"ret": 0}
        result["baginfo"] = the_bag.update()
    va["finishedPalaces"] = []
    va["curPalaceBigs"].append(nxt)
    _save(world, info)
    return {**result, "ret": 1, **va}
