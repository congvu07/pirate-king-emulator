"""Haki (``rpcfw/module/haki``): trials in 8 arenas (16 after ``levelupHakiScene``) that earn haki points, spent on
heroes' haki levels.

* A trial (``DOMINEER_SCENE`` of the current arena) is won with ``victoryProbability`` / 10000 and earns attack,
  defence or HP haki points (``winDrop`` / ``lossDrop``; HP only from arena 5, Ashura points in the upper arenas);
  winning moves up an arena, losing down. Belly trials cost 100000 and one of the day's trials (20 more a day, up to
  120); gold trials cost 200, 400, then 1000 gold and always win in the lower arenas. ``allTrial`` runs 20 belly
  trials; ``allGoldTrial`` 10 or 100 gold ones (adding 35 / 350 HP and Ashura points).
* ``addProperty`` moves points onto a hero's haki (``DOMINEER_PROPERTY``: a level per ``upgradeNeed`` points).
  rpcfw only stored and showed hero haki: it never entered battle, nor does it here.

🧪 rpcfw took payments without checking them and let points go negative; here a trial needs its belly / gold (and a
belly trial left), and only points owned can be spent. ``convert`` turns a crewmate into its haki form
(``hero_convert.convert_haki``); for the main character rpcfw called a method it lacked, so that is refused. Not
ported: ``hakiReturn`` (empty in rpcfw).
"""

from __future__ import annotations

import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import hero, switch, task, user

TABLE = "t_haki"
FIELDS = ["scene_level", "bellyTimes", "goldTimes", "time", "va_hakiInfo"]
#: ``SwitchDef::HAKI``; ``TaskOperateType::HAKI_TRIAL`` / ``HAKI_MASTER``
SWITCH_HAKI = 54
OPERATE_HAKI_TRIAL, OPERATE_HAKI_MASTER = 52, 56
DAILY_BELLY_TIMES, MAX_BELLY_TIMES = 20, 120
TRIAL_BELLY = 100000
TRIAL_GOLD = (200, 400, 1000)
ALL_TRIAL_BELLY, ALL_TRIAL_TIMES = 2000000, 20
ALL_GOLD = {10: ((8600, 9400, 10000), 35), 100: ((98600, 99400, 100000), 350)}
KEYS = (None, "attack", "defense", "hp", "xiuluo")
#: ``HeroObj::addProperty``: the attribute each haki raises
AFFIX = {"attack": 61, "defense": 1, "hp": 60, "xiuluo": 56}
MODULUS = {"attack": "forceModulus", "defense": "knowledgeModulus", "hp": "DomineerModulus",
           "xiuluo": "AshuraModulus"}


def _uid(session: Session) -> int:
    assert session.uid is not None
    if not switch.is_open(session.world, session.uid, SWITCH_HAKI):
        raise RpcError("fake", "haki is not open")
    return session.uid


def load(world: World, uid: int) -> dict[str, Any]:
    """``HakiLogic::hakiInfo``: the row (made on first use); a new game day gives back 20 belly trials (up to 120)
    and the gold trials' price."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    now = int(time.time())
    if row is None:
        row = {"scene_level": 0, "bellyTimes": DAILY_BELLY_TIMES, "goldTimes": 0, "time": now,
               "va_hakiInfo": {"arenaId": 1, "attack": 0, "defense": 0, "hp": 0, "master": 0, "xiuluo": 0}}
        world.database.insert(TABLE, {"uid": uid, **row})
    for key in FIELDS[:-1]:
        row[key] = int(row[key])
    row["va_hakiInfo"] = {k: int(v) for k, v in dict(row["va_hakiInfo"]).items()}
    if not is_same_day(row["time"], 14400):
        row["bellyTimes"] = min(MAX_BELLY_TIMES, row["bellyTimes"] + DAILY_BELLY_TIMES)
        row.update(goldTimes=0, time=now)
        _save(world, uid, row)
    return row


def _save(world: World, uid: int, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: row[k] for k in FIELDS}, [("uid", "=", uid)])


def _bounds(level: int) -> tuple[int, int]:
    return (1, 8) if level == 0 else (9, 16)


def _fight(world: World, row: dict[str, Any], result: dict[str, Any], sure_below: int | None = None) -> bool:
    """One trial in the current arena; adds the points to ``row`` and ``result``. Returns whether it was won."""
    va, level = row["va_hakiInfo"], row["scene_level"]
    arena = va["arenaId"]
    config = world.table("DOMINEER_SCENE")[arena]
    roll = random.randint(1, 10000)
    if sure_below is not None and arena < sure_below + 8 * level:
        roll = int(config["victoryProbability"])
    ashura = 0
    if arena < (5 if level == 0 else 13):
        kind = random.randint(1, 2)
    else:
        kind = random.randint(1, 3)
        drop = config.get("winAshuraDrop") or {}
        if level == 1 and drop and random.randint(1, 10000) <= int(config.get("AshuraDropRate") or 0):
            ashura = random.randint(int(drop[0]), int(drop[1]))
    low, high = _bounds(level)
    won = roll <= int(config["victoryProbability"])
    span = config["winDrop" if won else "lossDrop"][kind]
    points = random.randint(int(span[0]), int(span[1]))
    va["arenaId"] = min(arena + 1, high) if won else max(arena - 1, low)
    if won and level == 1:
        va["xiuluo"] += ashura
        result["xiuluo"] = result.get("xiuluo", 0) + ashura
    key = KEYS[kind]
    assert key is not None
    va[key] += points
    result[key] = result.get(key, 0) + points
    return won


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("haki.gethakiInfo")
def get_haki_info(session: Session) -> dict[str, Any]:
    """🧪 Answered before haki opens too (rpcfw refused): the client loads it with the hero list."""
    assert session.uid is not None
    return load(session.world, session.uid)


@rpc("haki.hakiInfo")
def haki_info(session: Session) -> dict[str, Any]:
    row = load(session.world, _uid(session))
    result = {k: v for k, v in row.items() if k not in ("va_hakiInfo", "time")}
    result["hakiInfo"] = row["va_hakiInfo"]
    return result


@rpc("haki.trial")
def trial(session: Session, kind: Any) -> dict[str, Any]:
    """One trial: 1 = belly, 2 = gold."""
    world, uid, kind = session.world, _uid(session), int(kind)
    row = load(world, uid)
    sure = None
    if kind == 1:
        if row["bellyTimes"] <= 0 or not user.add_resource(world, uid, "belly_num", -TRIAL_BELLY):
            raise RpcError("fake", "no belly trial left")
        row["bellyTimes"] -= 1
    elif kind == 2:
        gold = TRIAL_GOLD[min(row["goldTimes"], len(TRIAL_GOLD) - 1)]
        if not user.add_resource(world, uid, "gold_num", -gold):
            raise RpcError("fake", "not enough gold")
        row["goldTimes"] += 1
        sure = 6  # gold trials always win below arena 6 (14 in the upper scene)
    else:
        raise RpcError("fake", f"no trial type {kind}")
    result: dict[str, Any] = {}
    won = _fight(world, row, result, sure)
    result["isWin"] = "win" if won else "lose"
    row["time"] = int(time.time())
    _save(world, uid, row)
    result["arenaId"] = row["va_hakiInfo"]["arenaId"]
    task.notify_operate(world, uid, OPERATE_HAKI_TRIAL)
    return result


@rpc("haki.allTrial")
def all_trial(session: Session, kind: Any = 1) -> dict[str, Any]:
    """Twenty belly trials for 2000000 belly."""
    world, uid = session.world, _uid(session)
    row = load(world, uid)
    if row["bellyTimes"] < ALL_TRIAL_TIMES or not user.add_resource(world, uid, "belly_num", -ALL_TRIAL_BELLY):
        raise RpcError("fake", "not enough belly trials or belly")
    result: dict[str, Any] = {"attack": 0, "defense": 0, "hp": 0, "master": 0, "xiuluo": 0, "winCount": 0,
                              "loseCount": 0}
    for _ in range(ALL_TRIAL_TIMES):
        result["winCount" if _fight(world, row, result) else "loseCount"] += 1
    row["bellyTimes"] -= ALL_TRIAL_TIMES
    row["time"] = int(time.time())
    _save(world, uid, row)
    result["arenaId"] = row["va_hakiInfo"]["arenaId"]
    task.notify_operate(world, uid, OPERATE_HAKI_TRIAL)
    return result


@rpc("haki.allGoldTrial")
def all_gold_trial(session: Session, kind: Any) -> dict[str, Any]:
    """10 or 100 gold trials at once, with a bonus of 35 / 350 HP and Ashura points."""
    world, uid, kind = session.world, _uid(session), int(kind)
    if kind not in ALL_GOLD:
        raise RpcError("fake", f"no batch of {kind}")
    row = load(world, uid)
    prices, bonus = ALL_GOLD[kind]
    gold = prices[min(row["goldTimes"], len(prices) - 1)]
    if not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "not enough gold")
    va = row["va_hakiInfo"]
    va["hp"] += bonus
    va["xiuluo"] += bonus
    result: dict[str, Any] = {"attack": 0, "defense": 0, "hp": bonus, "master": 0, "xiuluo": bonus, "winCount": 0,
                              "loseCount": 0}
    row["goldTimes"] += kind
    row["time"] = int(time.time())
    for _ in range(kind):
        result["winCount" if _fight(world, row, result, 6) else "loseCount"] += 1
    _save(world, uid, row)
    result["arenaId"] = va["arenaId"]
    task.notify_operate(world, uid, OPERATE_HAKI_TRIAL)
    return result


@rpc("haki.addProperty")
def add_property(session: Session, htid: Any, properties: Any) -> dict[str, Any]:
    """Spend haki points on a recruited hero's haki (``HeroObj::addProperty``); answers the hero's haki."""
    world, uid = session.world, _uid(session)
    spend = {str(k): int(v) for k, v in dict(properties).items()}
    row = load(world, uid)
    va = row["va_hakiInfo"]
    if any(k not in AFFIX and k != "master" or v < 0 or va.get(k, 0) < v for k, v in spend.items()):
        raise RpcError("fake", "not enough haki points")
    target = next((r for r in hero.recruited(world, uid).values() if int(r["htid"]) == int(htid)), None)
    if target is None:
        raise RpcError("fake", f"hero {htid} is not recruited")
    hakis = target["va_hero"].setdefault("haki", {})
    for key, value in spend.items():
        va[key] -= value
        entry = hakis.setdefault(key, {"level": 0, "expe": 0, "property": {}})
        config = world.table("DOMINEER_PROPERTY")[int(entry["level"])]
        entry["expe"] = int(entry["expe"]) + value
        if key == "master":
            if entry["expe"] >= int(config["DomineerUpgrade"]):
                entry["level"] = int(entry["level"]) + 1
            continue
        if entry["expe"] >= int(config["upgradeNeed"]):
            entry["level"] = int(entry["level"]) + 1
        gain = int(int(config[MODULUS[key]]) * value * 0.0001)
        stats = {int(k): int(v) for k, v in dict(entry.get("property") or {}).items()}
        stats[AFFIX[key]] = stats.get(AFFIX[key], 0) + gain
        entry["property"] = stats
    hero.save(world, target)
    _save(world, uid, row)
    result: dict[str, Any] = hakis
    return result


@rpc("haki.levelupHakiScene")
def levelup_haki_scene(session: Session) -> str:
    """Move to the upper arenas (9–16)."""
    world, uid = session.world, _uid(session)
    row = load(world, uid)
    row["scene_level"] = 1
    row["va_hakiInfo"]["arenaId"] = 9
    _save(world, uid, row)
    task.notify_operate(world, uid, OPERATE_HAKI_MASTER)
    return "ok"


@rpc("haki.convert")
def convert(session: Session, htid: Any) -> None:
    """A recruited crewmate becomes its ``DOMINEER_HERO`` form."""
    from . import hero_convert

    world, uid = session.world, _uid(session)
    if hero.is_master_hero(int(htid)):
        raise RpcError("fake", "rpcfw had no haki conversion for the main character")
    row = next((r for r in hero.recruited(world, uid).values() if int(r["htid"]) == int(htid)), None)
    if row is None:
        raise RpcError("fake", f"hero {htid} is not recruited")
    hero_convert.convert_haki(world, uid, row)


@rpc("haki.notifyOpenUi")
def notify_open_ui(session: Session) -> None:
    """Not in rpcfw's interface (commented out): nothing to do."""
    return None


@rpc("haki.hakiReturn")
def haki_return(session: Session, htid: Any = None, haki_info: Any = None) -> None:
    """``Haki::hakiReturn``: empty in rpcfw (answers null, changes nothing)."""
