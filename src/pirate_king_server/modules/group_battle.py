"""Team battle with robot teammates: copy group armies ("军团", ``rpcfw/module/copy`` ``GroupBattleBase`` and
``AutoGroupBattle``; client ``TeamModule``).

The player builds a team in the client from robots (saved with ``copy.saveInviteSetting`` /
``saveCommonGroupBattleInviteSetting``) and starts it with ``copy.startAutoAttack`` (activity armies) or
``copy.startCommonGroupBattleAutoAttack`` (normal armies). The team (the player first, then the robots' formations
as they are in the database) fights the army's monster teams in sequence on three lines
(``battle.do_multi_hero``). Only the player is rewarded: a win costs one of the day's attacks and the army's
execution and pays belly, experience points, prestige, hero experience (the leader gets ``captain_exp`` /
``captain_experience`` per mille more) and the army's drops; win or lose, heroes keep their hp and the army's
cooldown applies.

* Attacks: 10 a day for normal armies, saved up to ``TOP_LIMIT`` 9; 4 a day per activity army.
* Activity armies give 1.2 × experience points from 11:00 to 13:00 and 19:00 to 22:00.

🧪 Invented for a server with one player: the original allowed only mutual friends (and vassals) as robots. Other
characters cannot add you back here, so every character on your friend list counts (``friend.getBestFriend``
lists them all). Up to 2 friends and 2 vassals per team, as in the original.

Not ported: the live team lobby (``copy.createTeam`` / ``joinTeam``, ``team.*`` beyond an empty ``team.enter``),
``copy.autoAttackByGold`` (VIP sweep), vassals (``vassal.getVassalUserInfo`` answers none), achievements, chat
announcements, festival points, and the ``team.reBattleResult`` push (the answer already carries the result).
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from ..battle import creature
from ..battle.hero import user_formation
from ..rpc import RpcError, Session, rpc
from ..util import days_between, is_same_day
from ..world import World
from . import bag, battle, copy, daytask, friend, item, task, user

TABLE = "t_group_battle"
#: ``CopyConf``
REFRESH_TIME = copy.REFRESH_TIME
DAY_GROUP_TIMES, DAY_ACTIVITY_TIMES = copy.DAY_GROUP_TIMES, copy.DAY_ACTIVITY_TIMES
MUST_FRIEND_NUM = MUST_INFERIOR_NUM = 2
MAX_INVITES = 4
EXPERIENCE_ADDITION = 1.2
GROUP_ADD_SCALE = (("11:00:00", "13:00:00"), ("19:00:00", "22:00:00"))
BACK_GROUND, MUSIC_ID = 31, 9
#: ``BattleType::GUILD_SINGLE`` / ``TEAM``, ``BattleConf::MAX_ARENA_COUNT``
TYPE_GUILD_SINGLE, TYPE_TEAM, MAX_ARENA_COUNT = 5, 7, 3
#: ``TopLimitDef::GROUP_BATTLE_MAX_TIME``
LIMIT_GROUP_BATTLE = 9
#: ``CopyDef::DE_XIAO_DUI``: "<name>'s team"
TEAM_SUFFIX = "的小队"
PUSH_TEAM_PRIZE = "copy.copyTeamPrize"


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _army(world: World, enemy_id: int) -> dict[str, Any]:
    army = world.table("GROUP_ARMY").get(enemy_id)
    if not isinstance(army, dict):
        raise RpcError("fake", f"no group army {enemy_id}")
    return army


# -- the player's row: attacks left and robots ----------------------------------------------------------------------
def _load(world: World, uid: int) -> dict[str, Any]:
    """``__getCurUserGroupBattleInfo`` (``CopyDao::initGroupBattle`` when missing)."""
    row = world.database.select_one(TABLE, None, [("uid", "=", uid), ("status", "!=", 0)])
    if row is None:
        row = {"uid": uid, "normal_times": DAY_GROUP_TIMES, "normal_last_time": int(time.time()),
               "activity_last_time": 0, "va_copy_info": {"copy_times": {}, "invite_set": {}}, "status": 1}
        if not world.database.insert(TABLE, row, ignore=True):
            world.database.update(TABLE, row, [("uid", "=", uid)])
    va = dict(row["va_copy_info"] or {})
    va["copy_times"] = {int(k): int(v) for k, v in dict(va.get("copy_times") or {}).items()}
    va["invite_set"] = {int(k): dict(v) for k, v in dict(va.get("invite_set") or {}).items()}
    row["va_copy_info"] = va
    return row


def _save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: v for k, v in row.items() if k != "uid"}, [("uid", "=", row["uid"])])


def _activity_times(world: World, row: dict[str, Any]) -> dict[int, int]:
    """``__getActivityBattleTimes``: refilled every game day."""
    times: dict[int, int] = row["va_copy_info"]["copy_times"]
    if not is_same_day(int(row["activity_last_time"]), REFRESH_TIME):
        row["activity_last_time"] = int(time.time())
        for enemy_id in times:
            times[enemy_id] = DAY_ACTIVITY_TIMES
        _save(world, row)
    return times


def _common_times(world: World, row: dict[str, Any]) -> int:
    """``__getCommonBattleTimes``: 10 more per game day, saved up to the cap."""
    if not is_same_day(int(row["normal_last_time"]), REFRESH_TIME):
        days = days_between(int(row["normal_last_time"]), REFRESH_TIME)
        row["normal_last_time"] = int(time.time())
        cap = int(world.table("TOP_LIMIT")[LIMIT_GROUP_BATTLE])
        row["normal_times"] = min(int(row["normal_times"]) + DAY_GROUP_TIMES * days, cap)
        _save(world, row)
    return int(row["normal_times"])


def _can_attack(world: World, uid: int, enemy_id: int) -> None:
    """``canAttackGroupEnemy``: the army's copy is open and the armies before it are beaten."""
    army = _army(world, enemy_id)
    copies = copy.Copies(world, uid)
    the_copy = copies.get(copy._int(army["copy_id"]))
    if the_copy is None:
        raise RpcError("fake", f"copy of group army {enemy_id} not opened")
    defeat = the_copy["va_copy_info"]["defeat_id_times"]
    for before in copy._values(army["con_enemies"]):
        if copy._int(before) != 0 and copy._int(before) not in defeat:
            raise RpcError("fake", f"group army {enemy_id} needs army {before}")


def _times_left(world: World, uid: int, row: dict[str, Any], enemy_id: int) -> int:
    """``getCurBattleTime``"""
    if copy._int(_army(world, enemy_id)["type"]) != copy.NORMAL_ENEMY:
        times = row["va_copy_info"]["copy_times"]
        if enemy_id not in times:
            _can_attack(world, uid, enemy_id)
            times[enemy_id] = DAY_ACTIVITY_TIMES
        return _activity_times(world, row).get(enemy_id, 0)
    return _common_times(world, row)


def _use_attack(world: World, uid: int, enemy_id: int) -> bool:
    """``addGroupBattleTimes``: one attack of the day spent; False when none was left."""
    row = _load(world, uid)
    if copy._int(_army(world, enemy_id)["type"]) == copy.NORMAL_ENEMY:
        row["normal_last_time"] = int(time.time())
        if int(row["normal_times"]) <= 0:
            return False
        row["normal_times"] = int(row["normal_times"]) - 1
    else:
        row["activity_last_time"] = int(time.time())
        times = row["va_copy_info"]["copy_times"]
        if int(times.get(enemy_id, 0)) <= 0:
            return False
        times[enemy_id] = int(times[enemy_id]) - 1
    _save(world, row)
    return True


# -- robots -----------------------------------------------------------------------------------------------------------
def _vassals(world: World, uid: int) -> set[int]:
    """``EnVassal::getArrVsl``: vassals are not ported."""
    return set()


def _check_invites(world: World, uid: int, uids: list[int]) -> bool:
    """``__checkUserConfig``: every robot is a vassal or a friend; at most 2 of each."""
    vassals, friends = _vassals(world, uid), set(friend.best_friend_uids(world, uid))
    vassal_num = friend_num = 0
    for other in uids:
        if other == uid:
            continue
        if other in vassals:
            vassal_num += 1
        elif other in friends:
            friend_num += 1
        else:
            return False
    return vassal_num <= MUST_INFERIOR_NUM and friend_num <= MUST_FRIEND_NUM


def _filter_invites(world: World, uid: int, invites: dict[int, dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """``__filterUserConfig`` + ``__subUnnecessaryFriends``: today's level and fight force; robots no longer
    friends or vassals drop out; more than 2 of a kind loses the lowest levels; more than 4 clears the list."""
    result: dict[int, dict[str, Any]] = {}
    for key, entry in invites.items():
        if not all(k in entry for k in ("uid", "utid", "uname")):
            continue
        other = int(entry["uid"])
        # Fight force (``getFightForce``, the client only shows it) is not ported: 0.
        result[key] = {**entry, "level": user.master_level(world, other), "fightForce": 0}
    if len(result) > MAX_INVITES:
        return {}
    vassals, best = _vassals(world, uid), set(friend.best_friend_uids(world, uid))
    friends: dict[int, int] = {}
    kept_vassals: dict[int, int] = {}
    for key, entry in list(result.items()):
        other = int(entry["uid"])
        if other == uid:
            continue
        if other in vassals:
            kept_vassals[key] = entry["level"]
        if other in best:
            friends[key] = entry["level"]
        if key not in friends and key not in kept_vassals:
            del result[key]

    def drop(count: int, kind: dict[int, int], other_kind: dict[int, int]) -> None:
        pure = sorted((level, key) for key, level in kind.items() if key not in other_kind)
        for _, key in pure[:count]:
            result.pop(key, None)

    if len(result) - len(friends) > MUST_INFERIOR_NUM:
        drop(len(result) - len(friends) - MUST_INFERIOR_NUM, kept_vassals, friends)
    if len(result) - len(kept_vassals) > MUST_FRIEND_NUM:
        drop(len(result) - len(kept_vassals) - MUST_FRIEND_NUM, friends, kept_vassals)
    return result


def _get_invites(session: Session) -> dict[int, dict[str, Any]]:
    world, uid = session.world, _uid(session)
    row = _load(world, uid)
    return _filter_invites(world, uid, row["va_copy_info"]["invite_set"]) if row["va_copy_info"]["invite_set"] else {}


def _save_invites(session: Session, invites: Any) -> str:
    world, uid = session.world, _uid(session)
    entries = dict(invites.items()) if isinstance(invites, dict) else dict(enumerate(invites or []))
    clean = {int(v["uid"]) if isinstance(v, dict) and "uid" in v else int(k): dict(v) if isinstance(v, dict) else {}
             for k, v in entries.items()}
    if not _check_invites(world, uid, list(clean)):
        return "err"
    row = _load(world, uid)
    if clean != row["va_copy_info"]["invite_set"]:
        row["va_copy_info"]["invite_set"] = clean
        _save(world, row)
    return "ok"


@rpc("copy.getInviteSetting")
def get_invite_setting(session: Session) -> dict[int, dict[str, Any]]:
    return _get_invites(session)


@rpc("copy.getCommonGroupBattleInviteSetting")
def get_common_invite_setting(session: Session) -> dict[int, dict[str, Any]]:
    return _get_invites(session)


@rpc("copy.saveInviteSetting")
def save_invite_setting(session: Session, invites: Any) -> str:
    return _save_invites(session, invites)


@rpc("copy.saveCommonGroupBattleInviteSetting")
def save_common_invite_setting(session: Session, invites: Any) -> str:
    return _save_invites(session, invites)


@rpc("copy.getCommonGroupArmyDefeatNum")
def get_common_group_army_defeat_num(session: Session) -> int:
    return _common_times(session.world, _load(session.world, _uid(session)))


@rpc("copy.getActivityGroupArmyDefeatNum")
def get_activity_group_army_defeat_num(session: Session) -> dict[int, int]:
    return _activity_times(session.world, _load(session.world, _uid(session)))


# -- the fight --------------------------------------------------------------------------------------------------------
def _before_attack(world: World, uid: int, enemy_id: int) -> str:
    """``beforeAttackCheck``: execution, cooldown, the army open, attacks left, the formation refilled."""
    army = _army(world, enemy_id)
    if user.current_execution(world, uid) < copy._int(army["need_execution"]):
        return "err"
    if time.time() < int(user.get_fields(world, uid, ["fight_cdtime"])["fight_cdtime"]):
        return "err"
    _can_attack(world, uid, enemy_id)
    if _times_left(world, uid, _load(world, uid), enemy_id) <= 0:
        return "err"
    checked = copy._check_formation(world, list(user_formation(world, uid)), copy.ARMY_TYPE_NML, 0)
    if checked == "not_enough_hp":
        return "hp"
    return "ok" if checked == "ok" else "err"


def _member(world: World, uid: int) -> dict[str, Any]:
    """A team member as the battle wants it (``doAttack``): the current formation with the heroes' current hp."""
    fighters = list(user_formation(world, uid))
    fields = user.get_fields(world, uid, ["uname", "cur_formation"])
    return {"name": fields["uname"], "level": user.master_level(world, uid), "isPlayer": True, "flag": 0,
            "formation": int(fields["cur_formation"]), "uid": uid, "arrHero": creature.formation_info(fighters)}


def _fight(world: World, enemy_id: int, team: list[int]) -> dict[str, Any]:
    """``doAttack``"""
    army = _army(world, enemy_id)
    if not copy._int(army["least_join_num"]) <= len(team) <= copy._int(army["max_join_num"]):
        raise RpcError("fake", f"group army {enemy_id} needs {army['least_join_num']} to {army['max_join_num']}")
    leader = user.get_fields(world, team[0], ["uname"])
    side1 = {"name": f"{leader['uname']}{TEAM_SUFFIX}", "level": user.master_level(world, team[0]),
             "members": [_member(world, member) for member in team]}
    teams = world.table("TEAM")
    side2 = {"name": army["name"], "level": copy._int(army["lv"]), "members": [
        {"name": teams[copy._int(t)]["display_name"], "level": copy._int(teams[copy._int(t)]["display_lv"]),
         "isPlayer": False, "flag": 0, "formation": copy._int(teams[copy._int(t)]["fid"]), "uid": copy._int(t),
         "arrHero": creature.formation_info(creature.boss_formation(world.store, copy._int(t)))}
        for t in copy._values(army["monster_list_ids"])]}
    extra = {"arrEndCondition": 0, "mainBgid": BACK_GROUND, "subBgid": BACK_GROUND, "mainMusicId": MUSIC_ID,
             "subMusicId": MUSIC_ID, "mainType": TYPE_GUILD_SINGLE, "subType": TYPE_TEAM}
    return battle.do_multi_hero(world, MAX_ARENA_COUNT, copy._int(army["max_win_times"]), side1, side2, extra)


def _experience_addition(world: World, enemy_id: int, now: datetime | None = None) -> float:
    """``__experienceAddition``: activity armies give more during the two daily windows."""
    if copy._int(_army(world, enemy_id)["type"]) != copy.REFRESH_ENEMY:
        return 1.0
    clock = (now or datetime.now()).strftime("%H:%M:%S")
    return EXPERIENCE_ADDITION if any(start <= clock <= end for start, end in GROUP_ADD_SCALE) else 1.0


def _check_prizes(session: Session, copies: copy.Copies, copy_id: int, enemy_id: int) -> None:
    """``__checkPrize``: the army's "beaten n times" prizes."""
    world = session.world
    prizes = world.table("PRIZE")
    the_copy = copies.get(copy_id)
    assert the_copy is not None
    va = the_copy["va_copy_info"]
    for prize_id in (copy._int(p) for p in copy._values(prizes["enemy"].get(enemy_id))):
        if not prize_id or va["prize_ids"].get(prize_id) is True:
            continue
        prize = prizes[prize_id]
        if copy._int(prize["type"]) == copy.DEFEATE_TIMES and \
                copy._int(prize["defeat_times"]) <= int(va["defeat_id_times"].get(enemy_id, 0)):
            va["prize_ids"][prize_id] = True
            copies.add_score(copy_id, copy._int(prize["score"]))
            session.values.setdefault("push.pending", []).append(
                (PUSH_TEAM_PRIZE, {"copyID": copy_id, "prizeID": prize_id}))


def _drop(world: World, uid: int, army: dict[str, Any]) -> dict[str, Any] | None:
    """``__dropOneManItem``: the army's drop tables into the bag (the temporary bag when full; lost when that is
    full too). The chat announcement is not ported."""
    drop_ids = copy._values(army["drop_ids"])
    if not drop_ids or drop_ids[0] in ("", 0, None):
        return None
    the_bag = bag.Bag(world, uid)
    items: list[dict[str, Any]] = []
    for drop_id in drop_ids:
        for item_id in bag.drop_items(world, copy._int(drop_id), uid):
            row = item.get(world, item_id)
            if not the_bag.add_item(item_id, True):
                item.delete(world, item_id)
            elif row is not None:
                items.append(item.info(world, row))
    return {"bag": the_bag.update(), "item": items}


def _reward(world: World, uid: int, enemy_id: int, after: dict[Any, Any], won: bool, leader: bool) -> dict[str, Any]:
    """``__executeWin`` / ``__executeLose``"""
    army = _army(world, enemy_id)
    team = list(after.get(uid) or [])
    cur_hp = copy._sub_hero_hp(world, team) if team else {}
    user.add_fight_cd_time(world, uid, copy._int(army["cd_time"]))
    belly = exp = experience = prestige = 0
    equip: dict[str, Any] = {"item": [], "bag": []}
    if won:
        equip = _drop(world, uid, army) or equip
        exp_add, experience_add = copy._guild_buffer(world, uid)
        experience_base = copy._int(army["init_experience"]) * copy._festival_override(world, copy.FESTIVAL_COPY)
        exp_base = copy._int(army["init_exp"]) * copy._festival_override(world, copy.FESTIVAL_BATTLE)
        per_mille = copy.LITTLE_WHITE_PERCENT
        exp_factor = 1 + exp_add / per_mille
        experience_factor = 1 + experience_add / per_mille
        if leader:
            exp_factor *= 1 + copy._int(army["captain_exp"]) / per_mille
            experience_factor *= 1 + copy._int(army["captain_experience"]) / per_mille
        exp, experience = int(exp_base * exp_factor), int(experience_base * experience_factor)
        user.add_execution(world, uid, -copy._int(army["need_execution"]))
        belly, prestige = copy._int(army["init_belly"]), copy._int(army["init_prestige"])
        experience = int(experience * _experience_addition(world, enemy_id))
        user.add_resource(world, uid, "belly_num", belly)
        user.add_resource(world, uid, "experience_num", experience)
        user.add_resource(world, uid, "prestige_num", prestige)
    heroes = copy._add_exp(world, uid, team, exp)
    fields = user.get_fields(world, uid, ["blood_package", "fight_cdtime"])
    return {"arrHero": heroes, "belly": belly, "exp": exp, "curHp": cur_hp,
            "bloodPackage": int(fields["blood_package"]), "experience": experience, "prestige": prestige,
            "equip": equip, "execution": user.current_execution(world, uid), "cd": int(fields["fight_cdtime"])}


class _Refused(Exception):
    pass


def _start(session: Session, team_list: Any, enemy_id: Any) -> Any:
    """``AutoGroupBattle::startAttack``"""
    world, uid = session.world, _uid(session)
    enemy_id = copy._positive(enemy_id)
    team = [int(t) for t in copy._values(team_list)]
    if not team or team[0] != uid:
        raise RpcError("fake", "the player leads the robot team")
    try:
        with world.database.transaction():  # a refused fight keeps nothing (the original saved only on "ok")
            checked = _before_attack(world, uid, enemy_id)
            if checked != "ok":
                raise _Refused(checked)
    except _Refused as refused:
        return str(refused)
    if not _check_invites(world, uid, team):
        return "err"
    result = _fight(world, enemy_id, team)
    server = result["server"]
    won = bool(server["result"])
    army = _army(world, enemy_id)
    if won:
        if not _use_attack(world, uid, enemy_id):
            return None
        copy_id = copy._int(army["copy_id"])
        copies = copy.Copies(world, uid)
        the_copy = copies.get(copy_id)
        if the_copy is None:
            raise RpcError("fake", f"copy {copy_id} not opened")
        defeat = the_copy["va_copy_info"]["defeat_id_times"]
        defeat[enemy_id] = int(defeat.get(enemy_id, 0)) + 1
        _check_prizes(session, copies, copy_id, enemy_id)
        copies.save(copy_id)
    reward = _reward(world, uid, enemy_id, server["battleInfo"], won, leader=True)
    if won:
        task.notify_beat_army(world, uid, enemy_id, "S")
        daytask.notify(world, uid, daytask.BEAT_SUCCESS)
    return {"client": result["client"], "server": {"result": won, "brid": server["brid"]}, "reward": reward}


@rpc("copy.startAutoAttack")
def start_auto_attack(session: Session, team_list: Any, enemy_id: Any) -> Any:
    return _start(session, team_list, enemy_id)


@rpc("copy.startCommonGroupBattleAutoAttack")
def start_common_group_battle_auto_attack(session: Session, team_list: Any, enemy_id: Any) -> Any:
    return _start(session, team_list, enemy_id)


# -- what the team window asks for besides robots ----------------------------------------------------------------------
@rpc("team.enter")
def team_enter(session: Session, room_id: Any = 0) -> list[Any]:
    """The live lobby's team list (lcserver): nobody else plays here, so it is always empty."""
    return []


@rpc("team.leave")
def team_leave(session: Session) -> str:
    return "ok"


@rpc("vassal.getVassalUserInfo")
def get_vassal_user_info(session: Session) -> dict[int, Any]:
    """Vassals are not ported: none."""
    return {}
