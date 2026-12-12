"""The campaign: story dungeons ("copies", ``rpcfw/module/copy``).

A copy is a chain of armies (btstore ``ARMY``, grouped by ``copy_id``). Beating an army opens the next ones
(``next_enemies``) and sometimes new copies; beating all of a copy's armies passes it (``isCopyOver``), which gives
its belly, experience and items and lets the player open its prize chests by score. ``CopyLogic::attack`` is the
fight: checks (execution, cooldown, quest, previous armies), the battle, then ``calculateFightRet``'s rewards.

Ported: ``Copy`` / ``CopyLogic`` / ``MyCopy`` / ``CopyDao`` / ``EnCopy`` for single-player copies. Not ported: group
battles (``createTeam``, ``joinTeam``, ``groupAttack``... they run through lcserver). Elite copies are in
``elitecopy.py``, the auto-battle in ``auto_atk.py``; refreshing armies (``CopyManager``, ``COPY_ACT``) exist in
the code but the game data defines none, so there are never any.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable, Mapping
from typing import Any

from ..battle import creature
from ..battle.creature import num
from ..battle.hero import HeroCreature, user_formation
from ..rpc import RpcError, Session, rpc
from ..util import DAY_OFFSET, is_same_day
from ..world import World
from . import achievements, battle, hero, item, switch, task, user

log = logging.getLogger(__name__)

TABLE = "t_copy"
#: ``CopyConf``
REFRESH_TIME = 14400  # the game day starts at 04:00 (Util::isSameDay's offset)
FD_NUMBER = 10  # first-down ranks kept per army
COIN_TIME = 60  # seconds of fight cooldown one gold clears
FORCE_FIGHT_COINS = 6
CAN_NOT_REFIGHT = 1
ARMY_TYPE_NML, ARMY_TYPE_NPC = 1, 2
#: 🧪 Asked for: campaign monsters with a million hp or more fight with half of it. From copy 10's second army the
#: data jumps from about 230,000 hp a monster to 10 million and more at the same level (Mr.9, army 915: 73 million
#: in all), out of reach without an overpowered team.
GIANT_HP, GIANT_HP_SCALE = 1_000_000, 0.5
#: 🧪 Asked for ("use the hp from 2013 until the new maps; adjust their hp so a player at that level can defeat
#: them"): campaigns 1-59 have 2013 monsters, whose hp ``legacy_stats.apply_monster_hp`` puts back. From campaign
#: 60 on the monsters are newer than the 2013 copy, and the 2022 data gives them 0.9 to 2.1 billion hp. There, a
#: monster fights with at most the 2013 hp curve extended to its level: the median 2013 campaign monster has
#: 404,420 hp at level 117, and the 2013 medians grow 8.54 % a level from level 95 (fitted; bosses are no stronger
#: per monster). That is 1.2 million at level 130, 6.2 million at 150, 21 million at 165; the 2022 data itself
#: follows it again from campaign 135 (7 million at level 163). Monsters below the curve keep their hp, and the
#: giant rule above applies only to the campaigns before 60.
FIRST_NEW_COPY = 60
CURVE_LEVEL, CURVE_HP, CURVE_GROWTH = 117, 404_420, 1.0854


def curve_hp(level: int) -> float:
    """The 2013 campaign hp curve at ``level`` (see ``FIRST_NEW_COPY``)."""
    return float(CURVE_HP * CURVE_GROWTH ** (level - CURVE_LEVEL))


def scale_campaign_monsters(copy_id: int, enemy: list[Any]) -> None:
    """The campaign hp rules (``GIANT_HP``, ``FIRST_NEW_COPY``) on a formation's monsters, in place."""
    for monster in enemy:
        if monster is None:
            continue
        full = monster.max_hp()
        if copy_id >= FIRST_NEW_COPY:
            cap = curve_hp(monster.get_level())
            if full > cap:
                monster.hp_scale = cap / full
        elif full >= GIANT_HP:
            monster.hp_scale = GIANT_HP_SCALE
REFRESH_ENEMY, NORMAL_ENEMY = 0, 1
NORMAL_COPY = 0
BELONG_GROUP = 2
GROUP_00 = 0
REPLAY_LIST_NUM, REPLAY_GROUP_NUM = 15, 5
DAY_GROUP_TIMES, DAY_ACTIVITY_TIMES = 10, 4
LITTLE_WHITE_PERCENT = 1000
CASE_INDEX = (1, 2, 4, 8)
#: ``CopyDef``
DEFEATE_APPRAISAL, DEFEATE_TIMES, DEFEATE_SPECIAL = 1, 2, 3
FORCE_ROUND = 1
#: ``BattleType::COPY``
BATTLE_TYPE_COPY = 9
#: ``SwitchDef::FUNCTION_CHANGE``: once open, heroes keep the hp they lose in fights.
SWITCH_FUNCTION_CHANGE = 11
#: ``GuildConf``: each guild exp/experience level adds 25 / 10000 (``GuildLogic::getBuffer``).
GUILD_BUFFER_PER_LEVEL = 25
#: ``FestivalDef::FESTIVAL_TYPE_COPY`` / ``FESTIVAL_TYPE_BATTLE`` reward columns, ``FestivalConf::FESTIVAL_PERCENT``.
FESTIVAL_COPY, FESTIVAL_BATTLE = "festival_copy_reward", "festival_battle_reward"
FESTIVAL_PERCENT = 10000
SESSION_COPY_ID = "global.copyId"
SESSION_RP_ENEMIES = "copy.rpEnemies"


def _int(value: Any) -> int:
    return int(num(value))


def _values(value: Any) -> list[Any]:
    if isinstance(value, Mapping):
        return list(value.values())
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def next_enemy(army: Mapping[str, Any]) -> int:
    """``ARMY.next_enemies[0]``: the army that follows (0 for a copy's last one, whose field is empty)."""
    following = _values(army["next_enemies"])
    return _int(following[0]) if following else 0


def _army(world: World, army_id: int) -> Mapping[str, Any]:
    army: Mapping[str, Any] | None = world.table("ARMY").get(army_id)
    if army is None:
        raise RpcError("fake", f"no army {army_id}")
    return army


def is_hero(hid: int) -> bool:
    """``HeroUtil::isHero``: player heroes have hids above 10000000 (monsters use their creature id)."""
    return int(hid) > 10000000


# -- the player's copies (MyCopy) ----------------------------------------------------------------------------------
class Copies:
    """``MyCopy``: the character's opened copies, ``copy_id`` -> ``t_copy`` row."""

    def __init__(self, world: World, uid: int) -> None:
        self.world, self.uid = world, uid
        rows = world.database.select(TABLE, None, [("uid", "=", uid), ("status", "!=", 0)])
        self.copies: dict[int, dict[str, Any]] = {int(r["copy_id"]): _normalise(r) for r in rows}

    def get(self, copy_id: int) -> dict[str, Any] | None:
        return self.copies.get(copy_id)

    def user_copies(self) -> dict[int, dict[str, Any]]:
        """``getUserCopies`` (``checkNeedOpenNewCopies`` first: copies opened by accepted quests)."""
        accepted = task.QuestBook(self.world, self.uid).accept
        for task_id, copy_ids in self.world.table("COPY")["task"].items():
            if int(task_id) in accepted:
                for copy_id in _values(copy_ids):
                    if int(copy_id) not in self.copies:
                        self.add(int(copy_id))
                        self.save(int(copy_id))
        return self.copies

    def add(self, copy_id: int) -> None:
        """``addNewCopy``"""
        if self.copies.get(copy_id):
            return
        if _int(self.world.table("COPY")[copy_id]["copy_type"]) == NORMAL_COPY:
            self.world.database.update(user.TABLE, {"copy_id": copy_id, "last_copy_time": int(time.time())},
                                       [("uid", "=", self.uid)])
        self.copies[copy_id] = {
            "uid": self.uid, "copy_id": copy_id, "raid_times": 0, "score": 0, "prized_num": 0,
            "va_copy_info": {"progress": {}, "defeat_id_times": {}, "id_appraisal": {}, "prize_ids": {}},
            "status": 1,
        }

    def save(self, copy_id: int) -> None:
        """``save`` (``CopyDao::updateCopyInfo``: insert or update)."""
        row = self.copies[copy_id]
        db = self.world.database
        if not db.update(TABLE, row, [("uid", "=", self.uid), ("copy_id", "=", copy_id)]):
            db.insert(TABLE, row)

    def is_enemy_defeated(self, enemy_id: int) -> int:
        """``isEnemyDefeated``: how many times ``enemy_id`` was beaten (0 = never)."""
        for copy in self.copies.values():
            times = copy["va_copy_info"]["defeat_id_times"].get(enemy_id)
            if times is not None:
                return int(times)
        return 0

    def add_score(self, copy_id: int, score: int) -> bool:
        """``addCopyScore``: True when the score reaches the last chest's."""
        copy = self.copies[copy_id]
        copy["score"] = int(copy["score"]) + score
        scores = _values(self.world.table("COPY")[copy_id].get("prize_scores"))
        return bool(scores) and copy["score"] >= _int(scores[-1])


def _normalise(row: dict[str, Any]) -> dict[str, Any]:
    """AMF maps come back with string keys from JSON-like storage; the code indexes them by army/prize id."""
    va = dict(row["va_copy_info"] or {})
    for key in ("progress", "defeat_id_times", "id_appraisal", "prize_ids"):
        value = va.get(key) or {}
        va[key] = {int(k): v for k, v in (value.items() if isinstance(value, Mapping) else enumerate(value))}
    row["va_copy_info"] = va
    return row


def open_new_copy(world: World, uid: int, copy_id: int) -> None:
    """``EnCopy::openNewCopy``"""
    copies = Copies(world, uid)
    copies.add(copy_id)
    copies.save(copy_id)


def check_task_open_copy(world: World, uid: int, task_id: int) -> None:
    """``EnCopy::checkTaskOpenCopy``: accepting some quests opens copies."""
    for copy_id in _values(world.table("COPY")["task"].get(task_id)):
        if int(copy_id):
            open_new_copy(world, uid, int(copy_id))


def is_enemy_defeated(world: World, uid: int, enemy_id: int) -> int:
    return Copies(world, uid).is_enemy_defeated(enemy_id)


def latest_enemies(session: Session, copy_id: int) -> list[Any]:
    """``CopyManager::getLatestEnemies``: the refreshing armies of ``COPY_ACT``. The game data defines no
    activity for any copy, so there are none."""
    session.values[SESSION_RP_ENEMIES] = {}
    return []


def _refresh_point(session: Session, world: World, enemy_id: int) -> int:
    """``getEnemyRefreshPointID``"""
    army = world.table("ARMY").get(enemy_id)
    if army is None or _int(army["refresh_army"]) != REFRESH_ENEMY:
        return 0
    rp = (session.values.get(SESSION_RP_ENEMIES) or {}).get(enemy_id, {})
    if "refreshPoint" not in rp:
        raise RpcError("fake", f"army {enemy_id} has no refresh point")
    return int(rp["refreshPoint"])


# -- defeat counters ---------------------------------------------------------------------------------------------
def _user_defeat(world: World, uid: int, enemy_id: int, rp_id: int) -> dict[str, int]:
    row = world.database.select_one("t_user_defeat", ["annihilate", "current_day"], [
        ("uid", "=", uid), ("army_id", "=", enemy_id), ("rp_id", "=", rp_id), ("status", "!=", 0)])
    return {"annihilate": 0, "current_day": 0} if row is None else {k: int(v) for k, v in row.items()}


def _server_defeat(world: World, enemy_id: int, group_id: int, rp_id: int) -> int:
    """``CopyDao::getServerDefeatNum`` (creates the counter at 0)."""
    where = [("army_id", "=", enemy_id), ("group_id", "=", group_id), ("rp_id", "=", rp_id)]
    row = world.database.select_one("t_server_defeat", ["annihilate"], [*where, ("status", "!=", 0)])
    if row is None:
        world.database.insert("t_server_defeat", {"annihilate": 0, "army_id": enemy_id, "group_id": group_id,
                                                  "rp_id": rp_id, "status": 1}, ignore=True)
        return 0
    return int(row["annihilate"])


def _game_day_start(now: int) -> int:
    """🧪 ``strtotime(date("Y-m-d ") . CopyConf::REFRESH_TIME)``: taken as today's 04:00, the game day's start."""
    day = time.localtime(now)
    start = int(time.mktime((day.tm_year, day.tm_mon, day.tm_mday, 0, 0, 0, 0, 0, -1))) + DAY_OFFSET
    return start


def _add_user_kill(world: World, uid: int, enemy_id: int, rp_id: int) -> None:
    """``addUserKillNum``"""
    defeat = _user_defeat(world, uid, enemy_id, rp_id)
    now = int(time.time())
    times = 1 if _game_day_start(now) > defeat["current_day"] else defeat["annihilate"] + 1
    values = {"annihilate": times, "current_day": now, "status": 1}
    where = [("uid", "=", uid), ("army_id", "=", enemy_id), ("rp_id", "=", rp_id)]
    if not world.database.update("t_user_defeat", values, where):
        world.database.insert("t_user_defeat", {"uid": uid, "army_id": enemy_id, "rp_id": rp_id, **values})


def _add_server_kill(world: World, enemy_id: int, group_id: int, rp_id: int) -> None:
    """``addServerKillNum``: +1 if nobody else counted meanwhile."""
    current = _server_defeat(world, enemy_id, group_id, rp_id)
    world.database.increment("t_server_defeat", {"annihilate": 1}, [
        ("army_id", "=", enemy_id), ("group_id", "=", group_id), ("rp_id", "=", rp_id),
        ("annihilate", "=", current), ("status", "!=", 0)])


def _check_server_defeat(world: World, uid: int, enemy_id: int, rp_id: int) -> dict[str, Any]:
    """``checkServerDefeat``: which counter the win goes to (and whether it costs gold)."""
    army = _army(world, enemy_id)
    group_id = 0
    fields = user.get_fields(world, uid, ["group_id", "gold_num"])
    if _int(army["belong"]) == BELONG_GROUP:
        group_id = int(fields["group_id"])
    free_time, max_defeat = _int(army["free_time"]), _int(army["max_defeat"])
    defeat = _user_defeat(world, uid, enemy_id, rp_id)
    if not is_same_day(defeat["current_day"], REFRESH_TIME) and defeat["annihilate"] >= free_time:
        server = _server_defeat(world, enemy_id, group_id, rp_id)
        if max_defeat != 0 and server >= max_defeat:
            times = defeat["annihilate"] - free_time
            if int(fields["gold_num"]) < FORCE_FIGHT_COINS + times * _int(army["need_gold"]):
                return {"ret": "no"}
            return {"annihilate": defeat["annihilate"], "ret": "force_ok"}
        return {"annihilate": server, "ret": "server_ok"}
    return {"annihilate": defeat["annihilate"], "ret": "user_ok"}


# -- checks before a fight ---------------------------------------------------------------------------------------
def _can_attack(world: World, uid: int, session: Session, copies: Copies, copy_id: int, enemy_id: int) -> str:
    """``canAttack``"""
    army = _army(world, enemy_id)
    fields = user.get_fields(world, uid, ["copy_execution", "fight_cdtime"])
    if int(fields["copy_execution"]) + user.current_execution(world, uid) < _int(army["need_execution"]):
        return "execution"
    if time.time() < int(fields["fight_cdtime"]):
        return "cd"
    copy = copies.get(copy_id)
    assert copy is not None
    defeat = copy["va_copy_info"]["defeat_id_times"]
    if enemy_id in defeat and _int(army.get("can_not_refight")) == CAN_NOT_REFIGHT:
        raise RpcError("fake", f"army {enemy_id} cannot be fought again")
    if _int(army["refresh_army"]) == REFRESH_ENEMY and enemy_id not in latest_enemies(session, copy_id):
        raise RpcError("fake", f"army {enemy_id} is not out")
    task_id = _int(army["task_id"])
    if enemy_id not in defeat and task_id and task_id not in task.QuestBook(world, uid).accept:
        raise RpcError("fake", f"army {enemy_id} needs quest {task_id}")
    for before in _values(army["con_enemies"]):
        if _int(before) != 0 and _int(before) not in defeat:
            return "enemy"
    return "ok"


def _npc_formation(world: World, uid: int, team_id: int, hids: list[Any]) -> list[creature.Creature | None]:
    """``EnFormation::getNpcFormation``: a story fight's fixed formation; slots marked 1 take the player's chosen
    heroes, others hold the story's own fighters."""
    team = world.table("TEAM").get(team_id)
    if team is None or len(hids) != 9:
        raise RpcError("fake", f"bad story formation {team_id}")
    result: list[creature.Creature | None] = []
    for i in range(9):
        slot, hid = _int(team["fmt"].get(i, 0)), int(hids[i] or 0)
        if (slot == 0 and hid != 0) or (slot == 1 and hid == 0):
            raise RpcError("fake", f"slot {i} of story formation {team_id} does not match")
        if slot == 1:
            row = hero.get_row(world, hid)
            if row is None or int(row["uid"]) != uid or int(row["status"]) != hero.STATUS_RECRUIT:
                raise RpcError("fake", f"hero {hid} is not recruited")
            result.append(HeroCreature(world, row))
        elif slot != 0:
            result.append(creature.Creature(world.store, slot))
        else:
            result.append(None)
    return result


class _NotEnoughHp(Exception):
    pass


def _check_formation(world: World, fighters: list[creature.Creature | None], army_type: int,
                     npc_team_id: int) -> str:
    """``EnFormation::checkUserFormation``: every player hero is refilled from the blood package first."""
    heroes = [f for f in fighters if isinstance(f, HeroCreature)]
    short = False
    for fighter in heroes:
        if not hero.set_to_max_hp(world, fighter.hero):
            short = True
    if short:
        return "not_enough_hp"
    if army_type != ARMY_TYPE_NPC and not heroes:
        return "nobody"
    if army_type == ARMY_TYPE_NPC and npc_team_id:
        wanted = sum(1 for i in range(9) if _int(world.table("TEAM")[npc_team_id]["fmt"].get(i, 0)) == 1)
        if len(heroes) != wanted:
            return "not_enough_girls"
    return "ok"


def victory_conditions(world: World, enemy_id: int) -> dict[str, Any]:
    """``getVictoryConditions``: an ally or a monster whose hp falls to a level ends the fight; round limits."""
    army = _army(world, enemy_id)
    result: dict[str, Any] = {}
    npc, monster = army["npc_condition"], army["monster_condition"]
    if _int(npc["id"]):
        result["team1"] = [[_int(npc["id"]), _int(npc["hp"])]]
    if _int(monster["id"]):
        result["team2"] = [[_int(monster["id"]), _int(monster["hp"])]]
    if army["fight_round"] not in ("", 0, None):
        result["attackRound"] = _int(army["fight_round"])
    if army["defend_round"] not in ("", 0, None):
        result["defendRound"] = _int(army["defend_round"])
    return result


# -- after a fight -----------------------------------------------------------------------------------------------
def _festival_override(world: World, column: str) -> float:
    """``EnFestival::getOverRide``: the festival running now (``JIERIHUODONG``) multiplies the reward."""
    now = time.strftime("%Y%m%d%H%M%S")
    for festival in world.table("JIERIHUODONG").values():
        if str(festival["festival_begin_date"]) <= now <= str(festival["festival_end_date"]):
            return 1 + num(festival[column]) / FESTIVAL_PERCENT
    return 1.0


def _guild_buffer(world: World, uid: int) -> tuple[int, int]:
    """``GuildLogic::getBuffer``: (battle exp, battle experience) additions of the character's guild."""
    from . import guild

    guild_id = guild.guild_id_of(world, uid)
    if not guild_id:
        return 0, 0
    row = world.database.select_one("t_guild", ["exp_level", "experience_level"], [("guild_id", "=", guild_id)])
    if row is None:
        return 0, 0
    return int(row["exp_level"]) * GUILD_BUFFER_PER_LEVEL, int(row["experience_level"]) * GUILD_BUFFER_PER_LEVEL


def is_copy_over(world: World, copies: Copies, copy_id: int) -> str:
    """``isCopyOver``: ``already`` passed, ``no``, or ``yes`` (passing it now: score and a raid are added)."""
    copy = copies.get(copy_id)
    if copy is not None and int(copy["raid_times"]) > 0:
        return "already"
    if copy is None or len(copy["va_copy_info"]["defeat_id_times"]) < _int(world.table("COPY")[copy_id]["enemy_num"]):
        return "no"
    achievements.notify(world, copies.uid, achievements.PASS_COPY, copy_id)
    if copies.add_score(copy_id, _int(world.table("COPY")[copy_id]["over_score"])):
        achievements.notify(world, copies.uid, achievements.GET_ALL_COPY_PRIZE, copy_id)
    copy["raid_times"] = int(copy["raid_times"]) + 1
    return "yes"


def _open_after(world: World, uid: int, copies: Copies, enemy_id: int, first_time: bool) -> None:
    """``needOpenNewCopies`` (with the elite stages the army opens, ``EnEliteCopy::openNewEliteCopy``) and
    ``needOpenNewActivityGroupEnemy``."""
    from . import elitecopy

    for copy_id in _values(world.table("COPY")["enemy"].get(enemy_id)):
        if _int(copy_id):
            copies.add(_int(copy_id))
            copies.save(_int(copy_id))
    for elite_id in elitecopy.opened_by(world, enemy_id):
        elitecopy.open_new(world, uid, elite_id)
    if not first_time:
        return
    group_armies = world.table("GROUP_ARMY")
    group_enemy = group_armies["act_enemies"].get(enemy_id) if "act_enemies" in group_armies else None
    if not group_enemy or _int(group_armies[_int(group_enemy)]["type"]) == NORMAL_ENEMY:
        return
    db = world.database
    row = db.select_one("t_group_battle", None, [("uid", "=", uid), ("status", "!=", 0)])
    if row is None:
        row = {"uid": uid, "normal_times": DAY_GROUP_TIMES, "normal_last_time": int(time.time()),
               "activity_last_time": 0, "va_copy_info": {"copy_times": {}, "invite_set": {}}, "status": 1}
        db.insert("t_group_battle", row)
    va = dict(row["va_copy_info"] or {})
    times = {int(k): v for k, v in (va.get("copy_times") or {}).items()}
    if _int(group_enemy) not in times:
        times[_int(group_enemy)] = DAY_ACTIVITY_TIMES
        va["copy_times"] = times
        db.update("t_group_battle", {"va_copy_info": va}, [("uid", "=", uid)])


def _drop_items(world: World, uid: int, enemy_id: int, copy_id: int, passed: bool) -> dict[str, Any]:
    """``dropItems``: the army's drop tables (and the accepted quests' for it), the copy's items when passed, and
    maybe a hero for the tavern. rpcfw announced none of these (its copy-end line needs ``need_msg``, 0 here)."""
    from . import bag

    army = _army(world, enemy_id)
    drop_ids = [*_values(army["drop_ids"]), *task.QuestBook(world, uid).drop_tables(enemy_id)]
    the_bag = bag.Bag(world, uid)
    items: list[dict[str, Any]] = []
    if drop_ids and drop_ids[0] not in ("", 0, None):
        for drop_id in drop_ids:
            dropped = bag.drop_items(world, _int(drop_id), uid)
            full = False
            for item_id in dropped:
                if full:
                    item.delete(world, item_id)
                    continue
                row = item.get(world, item_id)
                if not the_bag.add_item(item_id, True):
                    item.delete(world, item_id)
                    full = True
                elif row is not None:
                    items.append(item.info(world, row))
    copy_items = world.table("COPY")[copy_id].get("item_ids")
    if passed and copy_items:
        the_bag.add_items(item.add_many(world, {int(k): int(v) for k, v in copy_items.items()}, uid), True)
    bag_info = the_bag.update()
    hero_id = _int(army["drop_hero_id"])
    if hero_id:
        if random.randint(0, LITTLE_WHITE_PERCENT) < _int(army["drop_hero_weight"]):
            if not hero.add_new_hero_to_pub(world, uid, hero_id):
                hero_id = 0
        else:
            hero_id = 0
    return {"item": items, "bag": bag_info, "heroID": hero_id}


def _defeat_score(world: World, copies: Copies, copy_id: int, enemy_id: int, result: Mapping[str, Any]) -> list[int]:
    """``getDefeatScore``: the army's prizes earned by this win (times beaten, grade, special conditions)."""
    prizes = world.table("PRIZE")
    appraisal = battle.APPRAISAL[result["appraisal"]]
    if not prizes["enemy"].get(enemy_id) or appraisal > battle.APPRAISAL["D"]:
        return []
    copy = copies.get(copy_id)
    if copy is None:
        raise RpcError("fake", f"copy {copy_id} not opened")
    va = copy["va_copy_info"]
    earned: list[int] = []
    for prize_id in (_int(p) for p in _values(prizes["enemy"][enemy_id])):
        if va["prize_ids"].get(prize_id) is True:
            continue
        prize = prizes[prize_id]
        kind, won = _int(prize["type"]), False
        if kind == DEFEATE_TIMES:
            won = _int(prize["defeat_times"]) <= int(va["defeat_id_times"].get(enemy_id, 0))
        elif kind == DEFEATE_APPRAISAL:
            won = appraisal <= _int(prize["defeat_appraisal"])
        elif kind == DEFEATE_SPECIAL:
            cons = prize["sp_cons"]
            if _int(cons.get("appraisal")) and appraisal > _int(cons["appraisal"]):
                continue
            heroes = [h for h in result["team1"] if is_hero(h["hid"])]
            if _int(cons.get("cost_hp")):
                cost = sum(int(h["costHp"]) for h in heroes)
                total = sum(int(h["costHp"]) + int(h["hp"]) for h in heroes)
                if cost / total > _int(cons["cost_hp"]) / LITTLE_WHITE_PERCENT:
                    continue
            if _int(cons.get("fight_hero")) and len(heroes) > _int(cons["fight_hero"]):
                continue
            won = True
        if won:
            earned.append(prize_id)
            va["prize_ids"][prize_id] = True
            full = copies.add_score(copy_id, _int(prize["score"]))
            copies.save(copy_id)
            if full:
                achievements.notify(world, copies.uid, achievements.GET_ALL_COPY_PRIZE, copy_id)
    return earned


def _fight_result(session: Session, copies: Copies, copy_id: int, defeat_check: Mapping[str, Any],
                  first_time: bool, hp_out: dict[str, Any]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """``calculateFightRet``, the battle's callback: costs, counters, progress and rewards."""
    world, uid = session.world, session.uid
    assert uid is not None

    def calculate(result: dict[str, Any]) -> dict[str, Any]:
        enemy_id = int(result["uid2"])
        army = _army(world, enemy_id)
        if switch.is_open(world, uid, SWITCH_FUNCTION_CHANGE):
            hp_out["curHp"] = _sub_hero_hp(world, result["team1"])
        belly = exp = experience = prestige = gold = 0
        passed = False
        items: dict[str, Any] = {}
        prize_ids: list[int] = []
        user.add_fight_cd_time(world, uid, _int(army["cd_time"]))
        appraisal = battle.APPRAISAL[result["appraisal"]]
        if appraisal > battle.APPRAISAL["D"]:
            exp = _int(army["lose_exp"])
        else:
            need = _int(army["need_execution"])
            copy_execution = int(user.get_fields(world, uid, ["copy_execution"])["copy_execution"])
            if need - copy_execution > 0:
                user.sub_extra_execution(world, uid, "copy_execution", copy_execution)
                user.add_execution(world, uid, -(need - copy_execution))
            else:
                user.sub_extra_execution(world, uid, "copy_execution", need)
            belly, prestige = _int(army["init_belly"]), _int(army["init_prestige"])
            exp_add, experience_add = _guild_buffer(world, uid)
            experience = int(_int(army["init_experience"]) * (1 + experience_add / LITTLE_WHITE_PERCENT)
                             * _festival_override(world, FESTIVAL_COPY))
            exp = int(_int(army["init_exp"]) * (1 + exp_add / LITTLE_WHITE_PERCENT)
                      * _festival_override(world, FESTIVAL_BATTLE))
            task.notify_beat_army(world, uid, enemy_id, result["appraisal"])
            from . import daytask

            daytask.notify(world, uid, daytask.BEAT_SUCCESS)
            from . import festival

            festival.add_point(world, uid, festival.ELITE_COPY_ATK)
            if appraisal == battle.APPRAISAL["SSS"]:
                achievements.notify(world, uid, achievements.DEFEATE_ENEMY_SSS, enemy_id)
            if appraisal <= battle.APPRAISAL["S"]:
                achievements.notify(world, uid, achievements.DEFEATE_ENEMY_S_TIMES, enemy_id, 1)
            rp_id = _refresh_point(session, world, enemy_id)
            if defeat_check["ret"] == "user_ok":
                _add_user_kill(world, uid, enemy_id, rp_id)
            elif defeat_check["ret"] == "server_ok":
                group_id = int(user.get_fields(world, uid, ["group_id"])["group_id"])
                _add_server_kill(world, enemy_id, group_id, rp_id)
            elif defeat_check["ret"] == "force_ok":
                _add_user_kill(world, uid, enemy_id, rp_id)
                times = int(defeat_check["annihilate"]) - _int(army["free_time"])
                gold = FORCE_FIGHT_COINS + times * _int(army["need_gold"])
                user.add_resource(world, uid, "gold_num", -gold)
            if _int(army["refresh_army"]) == NORMAL_ENEMY:
                _open_after(world, uid, copies, enemy_id, first_time)
                copy = copies.get(copy_id)
                assert copy is not None
                va = copy["va_copy_info"]
                va["defeat_id_times"][enemy_id] = int(va["defeat_id_times"].get(enemy_id, 0)) + 1  # addKillNum
                achievements.notify(world, uid, achievements.DEFEATE_ENEMY_TIMES, enemy_id,
                                    va["defeat_id_times"][enemy_id])
                va["progress"].pop(enemy_id, None)  # saveProgress
                for following in _values(army["next_enemies"]):
                    va["progress"][_int(following)] = _int(following)
                if enemy_id not in va["id_appraisal"] or int(va["id_appraisal"][enemy_id]) > appraisal:
                    va["id_appraisal"][enemy_id] = appraisal
                if is_copy_over(world, copies, copy_id) == "yes":
                    task.notify_pass_copy(world, uid)
                    data = world.table("COPY")[copy_id]
                    experience += _int(data["experience"])
                    belly += _int(data["belly"])
                    passed = True
            items = _drop_items(world, uid, enemy_id, copy_id, passed)
            prize_ids = _defeat_score(world, copies, copy_id, enemy_id, result)
        user.add_resource(world, uid, "belly_num", belly)
        user.add_resource(world, uid, "experience_num", experience)
        user.add_resource(world, uid, "prestige_num", prestige)
        heroes = _add_exp(world, uid, result["team1"], exp)
        copies.save(copy_id)
        if gold:
            log.debug("uid %d paid %d gold to fight army %d again", uid, gold, enemy_id)
        return {"arrHero": heroes, "belly": belly, "exp": exp, "prizes": prize_ids, "experience": experience,
                "prestige": prestige, "equip": items}

    return calculate


def _add_exp(world: World, uid: int, team: list[Mapping[str, Any]], exp: int) -> dict[int, dict[str, Any]]:
    """The fight's exp, to the main character and every player hero who fought."""
    master = hero.master_row(world, uid)
    rows = [master] + [r for h in team if is_hero(h["hid"]) and int(h["hid"]) != int(master["hid"])
                       if (r := hero.get_row(world, int(h["hid"]))) is not None]
    result: dict[int, dict[str, Any]] = {}
    for row in rows:
        before = int(row["level"])
        hero.add_exp(world, row, exp, int(master["level"]))
        result[int(row["hid"])] = {"hid": int(row["hid"]), "htid": int(row["htid"]), "initial_level": before,
                                   "current_level": int(row["level"]), "current_exp": int(row["exp"]),
                                   "add_exp": exp}
    return result


def _sub_hero_hp(world: World, team: list[Mapping[str, Any]]) -> dict[int, int]:
    """``EnFormation::subUserHeroHp``: heroes keep their hp after the fight, then are refilled from the blood
    package as far as it goes; nobody is left at 0."""
    result: dict[int, int] = {}
    for fighter in team:
        if not is_hero(fighter["hid"]):
            continue
        row = hero.get_row(world, int(fighter["hid"]))
        if row is None:
            continue
        row["curHp"] = int(fighter["hp"])
        hero.set_to_max_hp(world, row, use_medical_room=True)
        if int(row["curHp"]) == 0:
            row["curHp"] = 1
            hero.save(world, row)
        result[int(row["hid"])] = int(row["curHp"])
    return result


def _first_down(world: World, uid: int, enemy_id: int, brid: int) -> bool:
    """``checkFirstDown``: the first ten characters to beat an army are ranked, with their replay."""
    ranks = world.database.select("t_first_down", ["uid", "rank"], [("army_id", "=", enemy_id)],
                                  order_by=[("rank", False)])
    top = int(ranks[0]["rank"]) if ranks else 0
    if top >= FD_NUMBER or any(int(r["uid"]) == uid for r in ranks):
        return False
    return bool(world.database.insert("t_first_down", {
        "uid": uid, "level": user.master_level(world, uid), "army_id": enemy_id, "rank": top + 1,
        "fd_time": int(time.time()), "fd_replay_id": brid}, ignore=True))


def _save_replay(world: World, uid: int, enemy_id: int, group_id: int, brid: int) -> None:
    """``checkSaveReplay``: the latest first wins over an army are kept for others to watch (15, or 5 per faction);
    the oldest is replaced."""
    rows = world.database.select("t_replay", ["uid"], [("army_id", "=", enemy_id), ("group_id", "=", group_id)],
                                 order_by=[("fight_time", True)]) or [{"uid": 0}]
    if any(int(r["uid"]) != 0 and int(r["uid"]) == uid for r in rows):
        return
    limit = REPLAY_LIST_NUM if group_id == GROUP_00 else REPLAY_GROUP_NUM
    values = {"uid": uid, "level": user.master_level(world, uid), "fight_time": int(time.time()),
              "fight_replay_id": brid}
    if len(rows) < limit:
        world.database.insert("t_replay", {**values, "army_id": enemy_id, "group_id": group_id}, ignore=True)
    else:
        world.database.update("t_replay", values, [("uid", "=", rows[0]["uid"]), ("army_id", "=", enemy_id)])


# -- RPC -----------------------------------------------------------------------------------------------------------
def _copies(session: Session) -> Copies:
    assert session.uid is not None
    return Copies(session.world, session.uid)


def _positive(value: Any) -> int:
    number = battle.intval(value)
    if number <= 0:
        raise RpcError("fake", f"invalid id {value!r}")
    return number


@rpc("copy.enterCopy")
def enter_copy(session: Session, copy_id: Any) -> str:
    copy_id = _positive(copy_id)
    if _copies(session).get(copy_id) is None:
        raise RpcError("fake", f"copy {copy_id} not opened")
    session.values[SESSION_COPY_ID] = copy_id
    return "ok"


@rpc("copy.leaveCopy")
def leave_copy(session: Session) -> str:
    session.values.pop(SESSION_COPY_ID, None)
    return "ok"


@rpc("copy.getUserLatestCopyInfo")
def get_user_latest_copy_info(session: Session) -> dict[str, Any]:
    """The newest normal copy opened."""
    copies = _copies(session).user_copies()
    if not copies:
        return {"copyInfo": [], "rpEnemies": []}
    table = session.world.table("COPY")
    latest = max((c for c in copies if _int(table[c]["copy_type"]) == NORMAL_COPY), default=0)
    return {"copyInfo": copies.get(latest), "rpEnemies": latest_enemies(session, latest)}


@rpc("copy.getCopiesInfoByCopyChooseID")
def get_copies_info_by_copy_choose_id(session: Session, cc_id: Any) -> dict[int, Any] | bool:
    """The opened copies of one map (``COPY_CHOOSE``); false when none is."""
    copies = _copies(session).user_copies()
    choose = session.world.table("COPY_CHOOSE").get(battle.intval(cc_id))
    if choose is None:
        raise RpcError("fake", f"no copy map {cc_id}")
    result = {_int(c): copies[_int(c)] for c in _values(choose["copy_ids"]) if _int(c) in copies}
    return result or False


@rpc("copy.getUserCopies")
def get_user_copies(session: Session) -> dict[int, Any]:
    return _copies(session).user_copies()


@rpc("copy.getUserCopiesByUid")
def get_user_copies_by_uid(session: Session, uid: Any) -> dict[int, Any]:
    """``EnCopy::getUserCopiesByUid`` (no quest check)."""
    return Copies(session.world, _positive(uid)).copies


@rpc("copy.getAllCopiesID")
def get_all_copies_id(session: Session) -> list[int]:
    return [int(c["copy_id"]) for c in _copies(session).user_copies().values()]


@rpc("copy.getCopyInfo")
def get_copy_info(session: Session, copy_id: Any) -> dict[str, Any]:
    copy_id = _positive(copy_id)
    return {"copyInfo": _copies(session).get(copy_id) or False, "rpEnemies": latest_enemies(session, copy_id)}


@rpc("copy.getEnemyDefeatNum")
def get_enemy_defeat_num(session: Session, enemy_id: Any) -> dict[str, int]:
    """Today's wins of the character and of the server over an army."""
    world, uid = session.world, session.uid
    assert uid is not None
    enemy_id = _positive(enemy_id)
    rp_id = _refresh_point(session, world, enemy_id)
    defeat = _user_defeat(world, uid, enemy_id, rp_id)
    times = defeat["annihilate"] if is_same_day(defeat["current_day"], REFRESH_TIME) else 0
    group_id = int(user.get_fields(world, uid, ["group_id"])["group_id"])
    return {"serverDefeat": _server_defeat(world, enemy_id, group_id, rp_id), "userDefeat": times}


@rpc("copy.isEnemyDefeated")
def is_enemy_defeated_rpc(session: Session, enemy_id: Any) -> int:
    return _copies(session).is_enemy_defeated(_positive(enemy_id))


@rpc("copy.getEnemiesDefeatNum")
def get_enemies_defeat_num(session: Session, enemy_ids: Any) -> dict[int, int]:
    if not isinstance(enemy_ids, (list, tuple, Mapping)):
        raise RpcError("fake", "army list expected")
    copies = _copies(session)
    return {battle.intval(e): copies.is_enemy_defeated(battle.intval(e)) for e in _values(enemy_ids)}


@rpc("copy.isCopyOver")
def is_copy_over_rpc(session: Session, copy_id: Any) -> str:
    """🧪 The original kept a "yes" (score and raid added) in the session until the next save; it is saved here."""
    copy_id = _positive(copy_id)
    copies = _copies(session)
    result = is_copy_over(session.world, copies, copy_id)
    if result == "yes":
        copies.save(copy_id)
    return result


@rpc("copy.getReplayList")
def get_replay_list(session: Session, enemy_id: Any) -> dict[str, Any]:
    """The kept replays and the first-down ranking of an army, with the characters' names."""
    world = session.world
    enemy_id = _positive(enemy_id)
    replays = world.database.select("t_replay", ["uid", "level", "group_id", "fight_replay_id"],
                                    [("army_id", "=", enemy_id)], order_by=[("fight_time", True)])
    ranks = world.database.select("t_first_down", ["uid", "level", "rank", "fd_replay_id"],
                                  [("army_id", "=", enemy_id)], order_by=[("rank", False)])
    for row in (*replays, *ranks):
        row["uname"] = user.get_fields(world, int(row["uid"]), ["uname"])["uname"]
    return {"replayList": replays or [{"fight_replay_id": 0, "group_id": 0, "uid": 0}],
            "rankList": ranks or [{"rank": 0, "uid": 0}]}


@rpc("copy.clearFightCdByGold")
def clear_fight_cd_by_gold(session: Session) -> int | str:
    """One gold per started minute of fight cooldown left."""
    world, uid = session.world, session.uid
    assert uid is not None
    fields = user.get_fields(world, uid, ["fight_cdtime", "gold_num"])
    left = int(fields["fight_cdtime"]) - int(time.time())
    if left <= 0:
        return 0
    cost = -(-left // COIN_TIME)
    if cost > int(fields["gold_num"]):
        return "err"
    world.database.update(user.TABLE, {"fight_cdtime": int(time.time())}, [("uid", "=", uid)])
    user.add_resource(world, uid, "gold_num", -cost)
    return cost


class _Abort(Exception):
    def __init__(self, value: Any) -> None:
        super().__init__()
        self.value = value


@rpc("copy.getPrize")
def get_prize(session: Session, copy_id: Any, case_id: Any) -> Any:
    """Open one of a copy's prize chests (0-3) once its score is reached: items, belly, gold, experience, prestige.
    Returns the bag's changed grids, or ``err``."""
    from . import bag

    world, uid = session.world, session.uid
    assert uid is not None
    copy_id, case_id = _positive(copy_id), battle.intval(case_id)
    copies = _copies(session)
    copy = copies.get(copy_id)
    data = world.table("COPY")[copy_id]
    scores, prize_ids = data.get("prize_scores") or {}, data.get("prize_ids") or {}
    if (not 0 <= case_id < len(CASE_INDEX) or not scores.get(case_id) or not prize_ids.get(case_id)
            or copy is None or _int(scores[case_id]) > int(copy["score"])
            or int(copy["prized_num"]) & CASE_INDEX[case_id]):
        return "err"
    prizes = _values(data.get(f"prize_type_values_0{case_id + 1}"))
    try:
        with world.database.transaction():
            the_bag = bag.Bag(world, uid)
            for prize in prizes:
                if _int(prize.get(0)) == 0:
                    items = data.get(f"prize_items_0{case_id + 1}") or {}
                    if not items.get("id"):
                        continue
                    if not the_bag.add_items(item.add(world, _int(items["id"]), _int(items["num"]), uid)):
                        raise _Abort("err")
            for prize in prizes:
                kind, amount = _int(prize.get(0)), _int(prize.get(1))
                column = {1: "belly_num", 2: "gold_num", 6: "experience_num", 7: "prestige_num"}.get(kind)
                if column:
                    user.add_resource(world, uid, column, amount)
            grids = the_bag.update()
            copy["prized_num"] = int(copy["prized_num"]) + CASE_INDEX[case_id]
            copies.save(copy_id)
    except _Abort as abort:
        return abort.value
    return grids


@rpc("copy.attack")
def attack(session: Session, copy_id: Any, enemy_id: Any, npc_team_id: Any = None, hero_list: Any = None) -> Any:
    """Fight an army of a copy. Returns ``hp`` (heroes cannot be refilled), ``cd`` (cooldown running) or the
    fight: ``{fightRet, bloodPackage, curHp, cd, reward, appraisal, prizeIDs}``."""
    world, uid = session.world, session.uid
    assert uid is not None
    copy_id, enemy_id = _positive(copy_id), _positive(enemy_id)
    army = world.table("ARMY").get(enemy_id)
    if army is None or _int(army["copy_id"]) != copy_id:
        raise RpcError("fake", f"army {enemy_id} is not in copy {copy_id}")
    team_id, army_type = _int(army["monster_list_id"]), _int(army["army_type"])
    copies = _copies(session)
    copy = copies.get(copy_id)
    if copy is None:
        raise RpcError("fake", f"copy {copy_id} not opened")
    npc_team = battle.intval(npc_team_id) if npc_team_id else 0
    if npc_team and hero_list and army_type == ARMY_TYPE_NPC:
        fighters = _npc_formation(world, uid, npc_team, _values(hero_list))
        formation_id = _int(world.table("TEAM")[team_id]["fid"])
    elif army_type == ARMY_TYPE_NML:
        fighters = list(user_formation(world, uid))
        formation_id = int(user.get_fields(world, uid, ["cur_formation"])["cur_formation"])
    else:
        raise RpcError("fake", f"army {enemy_id} cannot be fought this way")
    enemy = creature.boss_formation(world.store, team_id)
    scale_campaign_monsters(copy_id, enemy)
    try:
        with world.database.transaction():  # a refused fight changes nothing (rpcfw never saved the refill)
            checked = _check_formation(world, fighters, army_type, npc_team)
            if checked == "not_enough_hp":
                raise _NotEnoughHp
    except _NotEnoughHp:
        return "hp"
    if checked != "ok":
        raise RpcError("fake", f"formation refused: {checked}")
    allowed = _can_attack(world, uid, session, copies, copy_id, enemy_id)
    if allowed == "cd":
        return "cd"
    if allowed != "ok":
        raise RpcError("fake", f"cannot attack army {enemy_id}: {allowed}")
    rp_id = _refresh_point(session, world, enemy_id)
    defeat_check = _check_server_defeat(world, uid, enemy_id, rp_id)
    if defeat_check["ret"] == "no":
        raise RpcError("fake", "not enough gold to fight again")
    first_time = enemy_id not in copy["va_copy_info"]["defeat_id_times"]
    hp_out: dict[str, Any] = {"curHp": None}
    fields = user.get_fields(world, uid, ["uname", "group_id"])
    round_type = battle.ROUND_FORCE if _int(army["battle_type"]) == FORCE_ROUND else battle.ROUND_NORMAL
    result = battle.do_hero(
        world,
        {"name": fields["uname"], "level": user.master_level(world, uid), "isPlayer": True, "flag": 0,
         "formation": formation_id, "uid": uid, "arrHero": creature.formation_info(fighters)},
        {"name": army["name"], "level": army["lv"], "isPlayer": False, "flag": 0,
         "formation": _int(world.table("TEAM")[team_id]["fid"]), "uid": enemy_id,
         "arrHero": creature.formation_info(enemy)},
        round_type, _fight_result(session, copies, copy_id, defeat_check, first_time, hp_out),
        victory_conditions(world, enemy_id),
        {"bgid": _int(army["background_id"]), "musicId": army["music_path"], "type": BATTLE_TYPE_COPY})
    server = result["server"]
    if battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]:
        if _first_down(world, uid, enemy_id, int(server["brid"])):
            battle.set_permanent(world, int(server["brid"]))
            achievements.notify(world, uid, achievements.DEFEAT_ARMY_NO_1, enemy_id)
        if first_time and _int(army["refresh_army"]) == NORMAL_ENEMY:
            _save_replay(world, uid, enemy_id, int(fields["group_id"]), int(server["brid"]))
    else:
        achievements.notify(world, uid, achievements.DEFEAT_ARMY_LOSE, enemy_id, 1)
        achievements.notify(world, uid, achievements.LOSE_ENEMY_TIMES, 1)
    reward = dict(server["reward"])
    prize_ids = reward.pop("prizes")
    reward["equip"] = {k: v for k, v in reward["equip"].items() if k != "item"}
    after = user.get_fields(world, uid, ["blood_package", "fight_cdtime"])
    return {"fightRet": result["client"], "bloodPackage": after["blood_package"], "curHp": hp_out["curHp"],
            "cd": after["fight_cdtime"], "reward": reward, "appraisal": battle.APPRAISAL[server["appraisal"]],
            "prizeIDs": prize_ids}
