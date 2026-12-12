"""Elite campaign (``rpcfw/module/elitecopy``): harder replays of campaign stages, played as a run of armies.

* A stage opens when its ``ELITE_COPY.enemy_open`` army of the normal campaign is beaten (``copy`` calls
  :func:`open_new`, and :func:`info` catches up on armies beaten before). Stages are played in order: one can be
  entered only when every earlier opened stage is cleared and it is not past ``progress``.
* A run (``enterEliteCopy``) starts at the stage's first army with 3 lives (``coins``); each won fight moves on to
  the army's ``next_enemies``, each lost one costs a life (``byCoin`` buys one back for 10 + 5 × bought gold).
  Beating the stage's last army takes one of the day's tries (5 a day, saved up to ``TOP_LIMIT`` 2 = 25) and pays
  the stage's drops, experience, belly and prestige. The first clear moves ``progress`` on and puts the character
  on the stage's list of the latest five clearers.
* A cleared stage can be swept for gold (``passByGold``: VIP ``elitecopy_pass_gold``) for the same rewards.

The original kept the row in the session and saved it at the end of each call; here every call reads and writes
the database. Attacks count for activity and festival points (rpcfw announced no elite drops).
"""

from __future__ import annotations

import time
from typing import Any

from ..battle import creature
from ..battle.hero import user_formation
from ..rpc import RpcError, Session, rpc
from ..util import days_between, is_same_day
from ..world import World
from . import achievements, active, bag, battle, copy, item, switch, user

TABLE = "t_elite_copy"
PASS_TABLE = "t_copy_pass"
FIELDS = ["uid", "challenge_time", "challenge_times", "coins", "buy_coin_times", "progress", "va_copy_info"]

# EliteCopyConf
COINS = 3
CHALLENGE_TIMES = 5
REFRESH_TIME = 14400
COIN_INIT_GOLD = 10
COIN_UP_GOLD = 5
COPY_PASS_LIST = 5
FIRST_COPY_ID = 200001

TOP_LIMIT_ELITE = 2  # TopLimitDef::ELITE_COPY_MAX_TIME
SWITCH_ACTIVE = 21  # SwitchDef::ACTIVE: the activities button
SESSION_COPY_ID = "global.copyId"


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _stages(world: World) -> dict[int, Any]:
    return {int(k): v for k, v in world.table("ELITE_COPY").items() if k not in ("task", "enemy")}


def load(world: World, uid: int) -> dict[str, Any]:
    """``MyEliteCopy::__construct``: the row, made on first use."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid), ("status", "!=", 0)])
    if row is None:
        row = {"uid": uid, "challenge_time": int(time.time()), "challenge_times": CHALLENGE_TIMES, "coins": COINS,
               "buy_coin_times": 0, "progress": 0, "va_copy_info": {}}
        world.database.insert(TABLE, {**row, "status": 1})
    row = dict(row)
    row["va_copy_info"] = {
        int(k): {"copy_id": int(v["copy_id"]), "is_end": int(v["is_end"]), "enemy_id": int(v["enemy_id"]),
                 "defeat_id_times": {int(e): int(n) for e, n in dict(v.get("defeat_id_times") or {}).items()}}
        for k, v in dict(row["va_copy_info"] or {}).items()}
    for key in FIELDS[1:-1]:
        row[key] = int(row[key])
    return row


def save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: row[k] for k in FIELDS[1:]}, [("uid", "=", row["uid"])])


def _add_copy(row: dict[str, Any], copy_id: int) -> None:
    """``addNewCopy``"""
    if copy_id in row["va_copy_info"]:
        return
    row["va_copy_info"][copy_id] = {"copy_id": copy_id, "defeat_id_times": {}, "is_end": 0, "enemy_id": 0}
    if copy_id == FIRST_COPY_ID:
        row["progress"] = copy_id


def open_new(world: World, uid: int, copy_id: int) -> None:
    """``EnEliteCopy::openNewEliteCopy``"""
    row = load(world, uid)
    _add_copy(row, copy_id)
    save(world, row)


def opened_by(world: World, enemy_id: int) -> list[int]:
    """The elite stages a normal-campaign army opens (``ELITE_COPY['enemy']``)."""
    found = world.table("ELITE_COPY")["enemy"].get(enemy_id) or {}
    return [int(c) for c in dict(found).values() if int(c)]


def challenge_times(world: World, row: dict[str, Any], now: int | None = None) -> int:
    """``getTodayChallengeTimes``: 5 more for each game day begun since the last try, up to the cap."""
    now = int(time.time()) if now is None else now
    if not is_same_day(row["challenge_time"], REFRESH_TIME, now=now):
        days = days_between(row["challenge_time"], REFRESH_TIME, now=now)
        row["challenge_time"] = now
        row["challenge_times"] = min(row["challenge_times"] + CHALLENGE_TIMES * days,
                                     int(world.table("TOP_LIMIT")[TOP_LIMIT_ELITE]))
        save(world, row)
    return int(row["challenge_times"])


def _fix(world: World, row: dict[str, Any]) -> None:
    """``fixUserEliteInfo``: open stages whose army was beaten, then move ``progress`` past cleared stages."""
    changed, before = False, row["progress"]
    for copy_id, stage in _stages(world).items():
        if copy_id not in row["va_copy_info"] and copy.is_enemy_defeated(world, row["uid"], int(stage["enemy_open"])):
            _add_copy(row, copy_id)
            changed = True
    if FIRST_COPY_ID in row["va_copy_info"] and row["progress"] == 0:
        row["progress"] = FIRST_COPY_ID
    stages = _stages(world)
    progress = row["progress"]
    while row["va_copy_info"].get(progress, {}).get("is_end"):
        progress = int(stages[progress]["next_copy"])
        if progress not in row["va_copy_info"]:
            break
        row["progress"] = progress
    if changed or row["progress"] != before:
        save(world, row)


def user_info(world: World, uid: int) -> dict[str, Any]:
    """``getUserEliteInfo``"""
    row = load(world, uid)
    challenge_times(world, row)
    _fix(world, row)
    return row


def last_copy_id(world: World, uid: int, own: bool) -> int:
    """``EnEliteCopy::getUserLastEliteCopyID`` (``cur_elite_copy_id`` of user info): one's own is brought up to
    date first; another character's is read as stored (0 when never opened)."""
    if own:
        return int(user_info(world, uid)["progress"])
    row = world.database.select_one(TABLE, ["progress"], [("uid", "=", uid), ("status", "!=", 0)])
    return int(row["progress"]) if row else 0


def _can_enter(world: World, uid: int, row: dict[str, Any], copy_id: int) -> bool:
    """``canEnterCopy``"""
    if not switch.is_open(world, uid, SWITCH_ACTIVE) or copy_id not in row["va_copy_info"]:
        return False
    if row["progress"] != 0 and row["progress"] < copy_id:
        return False
    return all(info["is_end"] == 1 for info in row["va_copy_info"].values() if info["copy_id"] < copy_id)


def _pass_items(world: World, uid: int, copy_id: int) -> dict[str, Any]:
    """``getCopyPassItems``: the stage's drops; once the bag is full the rest of that drop is thrown away."""
    the_bag = bag.Bag(world, uid)
    items: list[dict[str, Any]] = []
    for drop_id in dict(_stages(world)[copy_id]["drop_ids"] or {}).values():
        if not int(drop_id):
            continue
        full = False
        for item_id in bag.drop_items(world, int(drop_id)):
            row = item.get(world, item_id)
            if not full and row is not None and the_bag.add_item(item_id, True):
                items.append(item.info(world, row))
            else:
                full = True
                item.delete(world, item_id)
    return {"item": items, "bag": the_bag.update()}


def _pay_stage(world: World, uid: int, copy_id: int) -> None:
    stage = _stages(world)[copy_id]
    user.add_resource(world, uid, "experience_num", int(stage["experience"]))
    user.add_resource(world, uid, "belly_num", int(stage["belly"]))
    user.add_resource(world, uid, "prestige_num", int(stage["prestige"]))
    from . import astrolabe

    astrolabe.add_stone(world, uid, int(stage.get("star") or 0))


def _save_pass(world: World, copy_id: int, uid: int, level: int) -> None:
    """``checkSavePassList``: the latest five first clearers of a stage."""
    rows = world.database.select(PASS_TABLE, ["uid"], [("copy_id", "=", copy_id)], order_by=[("pass_time", False)])
    if any(int(r["uid"]) == uid for r in rows):
        return
    values = {"copy_id": copy_id, "uid": uid, "lv": level, "pass_time": int(time.time())}
    if len(rows) < COPY_PASS_LIST:
        world.database.insert(PASS_TABLE, values)
    else:
        # rpcfw replaced row [4] of the newest-first list, i.e. the oldest of the five.
        world.database.update(PASS_TABLE, values, [("uid", "=", rows[-1]["uid"]), ("copy_id", "=", copy_id)])


def _reset_run(row: dict[str, Any]) -> None:
    """``resetCopyInfo``"""
    row["coins"], row["buy_coin_times"] = COINS, 0
    for info in row["va_copy_info"].values():
        info["enemy_id"], info["defeat_id_times"] = 0, {}


def _positive(value: Any) -> int:
    number = int(value)
    if number <= 0:
        raise RpcError("fake", f"bad id {value!r}")
    return number


@rpc("elitecopy.getEliteCopyInfo")
def get_elite_copy_info(session: Session) -> dict[str, Any]:
    row = user_info(session.world, _uid(session))
    result = {k: v for k, v in row.items() if k not in ("coins", "buy_coin_times")}
    result["max_coin"] = COINS
    return result


@rpc("elitecopy.enterEliteCopy")
def enter_elite_copy(session: Session, copy_id: Any) -> str:
    world, uid, copy_id = session.world, _uid(session), _positive(copy_id)
    row = user_info(world, uid)
    return _enter(session, row, copy_id)


def _enter(session: Session, row: dict[str, Any], copy_id: int) -> str:
    world, uid = session.world, _uid(session)
    if not _can_enter(world, uid, row, copy_id):
        raise RpcError("fake", f"cannot enter elite copy {copy_id}")
    if challenge_times(world, row) <= 0:
        raise RpcError("fake", "no tries left today")
    session.values[SESSION_COPY_ID] = copy_id
    row["coins"], row["buy_coin_times"] = COINS, 0  # startFight
    info = row["va_copy_info"][copy_id]
    info["enemy_id"], info["defeat_id_times"] = int(_stages(world)[copy_id]["army_id_01"]), {}
    save(world, row)
    return "ok"


@rpc("elitecopy.leaveEliteCopy")
def leave_elite_copy(session: Session) -> str:
    world = session.world
    row = load(world, _uid(session))
    _reset_run(row)
    save(world, row)
    session.values.pop(SESSION_COPY_ID, None)
    return "ok"


@rpc("elitecopy.restartEliteCopy")
def restart_elite_copy(session: Session, copy_id: Any) -> str:
    world, uid, copy_id = session.world, _uid(session), _positive(copy_id)
    row = user_info(world, uid)
    _reset_run(row)
    return _enter(session, row, copy_id)


@rpc("elitecopy.getPassUsers")
def get_pass_users(session: Session, copy_id: Any) -> list[dict[str, Any]]:
    """``getCopyPassList``: the latest clearers, newest first, with name and camp."""
    world, copy_id = session.world, _positive(copy_id)
    rows = world.database.select(PASS_TABLE, ["copy_id", "uid", "lv"], [("copy_id", "=", copy_id)],
                                 order_by=[("pass_time", False)])
    result = []
    for r in rows:
        entry = {"copy_id": int(r["copy_id"]), "uid": int(r["uid"]), "lv": int(r["lv"])}
        found = world.database.select_one(user.TABLE, ["uname", "group_id"], [("uid", "=", entry["uid"])])
        if found is not None:
            entry.update(uname=found["uname"], group_id=int(found["group_id"]))
        result.append(entry)
    return result


@rpc("elitecopy.attack")
def attack(session: Session, enemy_id: Any) -> Any:
    """Fight the run's current army (or one already beaten in this run). ``cd`` while the fight cooldown runs."""
    world, uid, enemy_id = session.world, _uid(session), _positive(enemy_id)
    army = world.table("ARMY").get(enemy_id)
    if army is None:
        raise RpcError("fake", f"no army {enemy_id}")
    fields = user.get_fields(world, uid, ["uname", "group_id", "fight_cdtime", "cur_formation"])
    if int(time.time()) < int(fields["fight_cdtime"]):
        return "cd"
    row = user_info(world, uid)
    if challenge_times(world, row) <= 0:
        raise RpcError("fake", "no tries left today")
    if row["coins"] < 0:
        raise RpcError("fake", "no lives left")
    copy_id = int(army["copy_id"])
    if not _can_enter(world, uid, row, copy_id):
        raise RpcError("fake", f"cannot enter elite copy {copy_id}")
    info = row["va_copy_info"][copy_id]
    if info["enemy_id"] != enemy_id and enemy_id not in info["defeat_id_times"]:
        raise RpcError("fake", f"army {enemy_id} is not next in the run")

    team_id = int(army["monster_list_id"])
    fighters: list[creature.Creature | None] = list(user_formation(world, uid))
    copy._check_formation(world, fighters, copy.ARMY_TYPE_NML, 0)  # rpcfw ignored the answer
    enemy = creature.boss_formation(world.store, team_id)
    level = user.master_level(world, uid)

    def calculate(result: dict[str, Any]) -> dict[str, Any]:
        """``calculateFightRet``: no experience for elite fights; the heroes are listed as they are."""
        return {"arrHero": copy._add_exp(world, uid, result["team1"], 0), "belly": 0, "exp": 0, "experience": 0,
                "prestige": 0}

    result = battle.do_hero(
        world,
        {"name": fields["uname"], "level": level, "isPlayer": True, "flag": 0,
         "formation": int(fields["cur_formation"]), "uid": uid, "arrHero": creature.formation_info(fighters)},
        {"name": army["name"], "level": army["lv"], "isPlayer": False, "flag": 0,
         "formation": int(world.table("TEAM")[team_id]["fid"]), "uid": enemy_id,
         "arrHero": creature.formation_info(enemy)},
        battle.ROUND_NORMAL, calculate, copy.victory_conditions(world, enemy_id),
        {"bgid": int(army["background_id"]), "musicId": army["music_path"], "type": copy.BATTLE_TYPE_COPY})
    server = result["server"]
    reward: Any = []
    if battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]:
        if copy_id == row["progress"]:
            copy._save_replay(world, uid, enemy_id, int(fields["group_id"]), int(server["brid"]))
        stage = _stages(world)[copy_id]
        if int(stage["last_enemy_id"]) == enemy_id:
            row["challenge_times"] -= 1
            row["challenge_time"] = int(time.time())
            if copy_id >= row["progress"]:  # needPassCopy: first clear
                if int(stage["next_copy"]) in row["va_copy_info"]:
                    row["progress"] = int(stage["next_copy"])
                info["is_end"] = 1
                _save_pass(world, copy_id, uid, level)
                achievements.notify(world, uid, achievements.PASS_COPY, copy_id)
            reward = _pass_items(world, uid, copy_id)
            _pay_stage(world, uid, copy_id)
            active.add_times(world, uid, active.ELITE_COPY)
            from . import festival

            festival.add_ex_point(world, uid, festival.EX_ELITE_COPY)
        elif enemy_id in info["defeat_id_times"]:
            info["defeat_id_times"][enemy_id] += 1
        else:
            info["defeat_id_times"][enemy_id] = 1
            info["enemy_id"] = copy.next_enemy(army)
    else:
        row["coins"] -= 1
    save(world, row)
    cd = int(user.get_fields(world, uid, ["fight_cdtime"])["fight_cdtime"])
    return {"fightRet": result["client"], "appraisal": battle.APPRAISAL[server["appraisal"]], "cd": cd,
            "reward": reward}


@rpc("elitecopy.passByGold")
def pass_by_gold(session: Session, copy_id: Any) -> Any:
    """Sweep a cleared stage: one of the day's tries and the VIP level's gold for the stage's rewards."""
    world, uid, copy_id = session.world, _uid(session), _positive(copy_id)
    if not switch.is_open(world, uid, SWITCH_ACTIVE):
        return "err"
    fields = user.get_fields(world, uid, ["vip", "gold_num"])
    gold = int(world.table("VIP")[int(fields["vip"])]["elitecopy_pass_gold"])
    if gold > int(fields["gold_num"]):
        return "err"
    row = user_info(world, uid)
    if row["va_copy_info"].get(copy_id, {}).get("is_end") != 1:
        raise RpcError("fake", f"elite copy {copy_id} not cleared yet")
    if challenge_times(world, row) <= 0:
        raise RpcError("fake", "no tries left today")
    bag_info = _pass_items(world, uid, copy_id)
    _pay_stage(world, uid, copy_id)
    active.add_times(world, uid, active.ELITE_COPY)
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_ELITE_COPY)
    user.add_resource(world, uid, "gold_num", -gold)
    row["challenge_times"] -= 1
    row["challenge_time"] = int(time.time())
    save(world, row)
    return bag_info


@rpc("elitecopy.byCoin")
def by_coin(session: Session) -> Any:
    """Buy back a life in the current run: 10 gold, 5 more for each one bought."""
    world, uid = session.world, _uid(session)
    row = user_info(world, uid)
    if row["coins"] >= COINS:
        raise RpcError("fake", "lives are full")
    gold = row["buy_coin_times"] * COIN_UP_GOLD + COIN_INIT_GOLD
    if gold > int(user.get_fields(world, uid, ["gold_num"])["gold_num"]):
        return "err"
    row["coins"] += 1
    row["buy_coin_times"] += 1
    user.add_resource(world, uid, "gold_num", -gold)
    save(world, row)
    return gold
