"""Achievements and titles (``rpcfw/module/achievements``).

Other modules report progress with :func:`notify` (``EnAchievements::notify``): a kind (``ACHIEVE.minor_type``) and
one or two values. Each kind has its rule:

* **record** kinds add the value to a running total kept in the achievement's row (``va_a_info[0]``) until it
  reaches ``condition[0]`` (fights, smelting, practice experience...);
* **record-times** kinds keep one total per ``condition[0]`` target (an army beaten with S, an Olympic rank...);
* **times** kinds need ``value == condition[0]`` and a second value of at least ``condition[1]``;
* **simple** kinds compare one value with ``condition[0]``, at least (levels, maxima) or equal (an id: a copy
  passed, a town reached, a pet or hero owned);
* special checks: equipment colour on one hero, every cabin's level, pet kinds, heroes at a level, arena climb in a
  day, total and current online time; guild kinds (401-403) are earned by the whole guild.

An earned achievement adds its ``score`` to the character's points (``t_user.achieve_point``; reported again as
``OFFER_BELLY``, so point totals are achievements too), gives its title, if any (``t_user_title``; a mail tells about
it), and, unless hidden, is pushed to the client as ``achievements.getNewAchievement``. rpcfw listed belly, gold,
experience and prestige in that mail without paying them; in this data they are all 0.

Titles: one may be shown (``setShowName``); its attributes count in battle (``battle/bonuses.title``) and it shows in
town. Titles with a ``last_time`` expire. Bounty points are achievement points × 10,000; their ``SALARY`` tier is the
daily bounty salary (``fetchSalary``, also part of ``charity.onClicktoFetchSalary``).

Opening prizes (``getPrizeStatus`` / ``fetchPrize``) ran in three-day rounds from the server's opening date; this
server has none, so they answer ``err``, as rpcfw did with ``GameConf::$NO_OPEN_PRIZE`` set.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import active, user

TABLE = "t_user_achieve"
TITLE_TABLE = "t_user_title"
GUILD_TABLE = "t_guild_achieve"
FIELDS = ["achieve_id", "is_show", "is_get", "get_time", "va_a_info"]
PUSH_NEW = "achievements.getNewAchievement"

# AchievementsDef
PASS_COPY, GET_ALL_COPY_PRIZE, DEFEATE_ENEMY_SSS, DEFEATE_ENEMY_S_TIMES = 101, 102, 103, 104
DEFEATE_ENEMY_TIMES, LOSE_ENEMY_TIMES = 105, 106
SAIL_BELLY, OFFER_BELLY, MAX_BELLY, MAX_PRESTIGE, MAX_EXPERIENCE, MAX_HEROS, LEVEL = 201, 202, 203, 204, 205, 206, 207
CABIN_LEVEL, HEROS_LEVEL, HERO_REBIRTH, ARRIVE_TOWN, COOK_DISHES_NUM, COOK_LEVEL = 208, 209, 210, 211, 212, 213
BAG_GRID_NUM, STORAGE_GRID_NUM, ITEM_REFORCE_LEVEL, ITEM_COLOR, HERO_ITEM_COLOR = 214, 215, 216, 217, 218
FORMATION_LEVEL, MAX_FRIENDS, TOTAL_ONLINE_TIME, KEEP_ONLINE_TIME, ARTIFICER_NUM = 219, 220, 221, 222, 223
SMELTING_QUALITY, TREASURE_QUALITY, ROB_TIMES, DAY_TASK_POINTS, DAY_TASK_COUNT_HIGH = 224, 225, 226, 227, 228
DAY_TASK_COUNT_ALL, TEAM_BATTLE_TIMES, PRACTICE_TOTAL_EXP, AUTO_ATK_TIMES, PET_TYPE_NUM = 229, 230, 231, 232, 233
PET_SKILL_TYPE_NUM, OWN_PET, SELL_DISH, SMELTING_TIMES, TREASURE_TIMES, REFORCE_OK_TIMES = 234, 235, 236, 237, 238, 239
REFORCE_ARM_COLOR_TIMES, HERO_LEVEL, OWN_HERO, HERO_GOOD_WILL_LV, LEARN_GOOD_WILL_SKILL_NUM = 240, 241, 242, 243, 244
GOOD_WILL_LEVEL = 245
RS_ATKED_TIMES, ATK_OTHERS_TIMES, ATK_RS_TIMES, INSPIRE_TIMES = 301, 302, 303, 305
ARENA_KEEP_WIN_NUM, ARENA_POSITION_UP, ARENA_NO_1 = 308, 309, 310
OLYMPIC_SIGN_TIMES, OLYMPIC_NO_TIMES, OLYMPIC_CHEER_TIMES = 311, 312, 313
PIRATE_BATTLE_ENEMIES_KILL, PIRATE_BATTLE_CONTIOUS_WIN, PIRATE_BATTLE_LOSE_CNT = 314, 315, 317
PIRATE_BATTLE_JIFEN_FIRST, PIRATE_BATTLE_RESOURCE_CNT, PIRATE_BATTLE_ROB_JIFEN_CNT, PIRATE_BATTLE_JOIN_CNT = (
    318, 319, 321, 322)
GUILD_ST_LEVEL, GUILD_MEMBER_NUM, GET_WORLD_RES = 401, 402, 403
KILL_WORLD_BOSS, WORLD_BOSS_NO1, ATTACK_WORLD_BOSS_TIMES, ACT_GROUP_ATK_TIMES = 501, 502, 503, 504
DEFEAT_ARMY_NO_1, DEFEAT_ARMY_LOSE = 601, 602
VIP_LEVEL = 701

OVER_DUE = 2
BOUNTY_PER = 10000
TOTAL_SHOW = 8
REFRESH_TIME = 14400
MAIL_ACHIEVEMENT = 601  # MailTemplateID::ACHIEVEMENT

RECORD = {PRACTICE_TOTAL_EXP, SMELTING_TIMES, AUTO_ATK_TIMES, TREASURE_TIMES, DAY_TASK_COUNT_HIGH, DAY_TASK_COUNT_ALL,
          RS_ATKED_TIMES, ATK_OTHERS_TIMES, ATK_RS_TIMES, ATTACK_WORLD_BOSS_TIMES, INSPIRE_TIMES, ACT_GROUP_ATK_TIMES,
          TEAM_BATTLE_TIMES, ROB_TIMES, LOSE_ENEMY_TIMES, REFORCE_OK_TIMES, LEARN_GOOD_WILL_SKILL_NUM,
          OLYMPIC_SIGN_TIMES, OLYMPIC_CHEER_TIMES, PIRATE_BATTLE_ENEMIES_KILL, PIRATE_BATTLE_RESOURCE_CNT,
          PIRATE_BATTLE_ROB_JIFEN_CNT, PIRATE_BATTLE_JOIN_CNT, PIRATE_BATTLE_LOSE_CNT}
RECORD_TIMES = {DEFEAT_ARMY_LOSE, DEFEATE_ENEMY_S_TIMES, OLYMPIC_NO_TIMES}
TIMES = {DEFEATE_ENEMY_TIMES, REFORCE_ARM_COLOR_TIMES, HERO_LEVEL, HERO_GOOD_WILL_LV}
AT_LEAST = {SAIL_BELLY, OFFER_BELLY, MAX_BELLY, MAX_PRESTIGE, MAX_EXPERIENCE, MAX_HEROS, LEVEL, HERO_REBIRTH,
            COOK_LEVEL, BAG_GRID_NUM, ITEM_REFORCE_LEVEL, FORMATION_LEVEL, ARTIFICER_NUM, SMELTING_QUALITY, SELL_DISH,
            PET_SKILL_TYPE_NUM, VIP_LEVEL, ARENA_NO_1, TREASURE_QUALITY, DAY_TASK_POINTS, WORLD_BOSS_NO1,
            MAX_FRIENDS, ITEM_COLOR, ARENA_KEEP_WIN_NUM, KILL_WORLD_BOSS, GOOD_WILL_LEVEL, PIRATE_BATTLE_JIFEN_FIRST,
            PIRATE_BATTLE_CONTIOUS_WIN}
EQUAL = {PASS_COPY, GET_ALL_COPY_PRIZE, DEFEATE_ENEMY_SSS, ARRIVE_TOWN, DEFEAT_ARMY_NO_1, OWN_PET, OWN_HERO}
GUILD_KINDS = {GUILD_ST_LEVEL, GUILD_MEMBER_NUM, GET_WORLD_RES}


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _values(value: Any) -> list[Any]:
    if isinstance(value, dict):
        return list(value.values())
    return list(value or [])


def _achieve(world: World, achieve_id: int) -> Any:
    return world.table("ACHIEVE")[achieve_id]


def _condition(world: World, achieve_id: int, index: int) -> int:
    return int(dict(_achieve(world, achieve_id)["condition"] or {}).get(index, 0) or 0)


def _of_kind(world: World, kind: int) -> list[int]:
    """``ACHIEVE_MINOR[kind]``: the kind's achievements, in the data's order."""
    return [int(a) for a in _values(world.table("ACHIEVE_MINOR").get(kind))]


# -- the character's achievements -----------------------------------------------------------------------------------
class Achievements:
    """``MyAchievements``: one character's rows and points."""

    def __init__(self, world: World, uid: int) -> None:
        self.world, self.uid = world, uid
        rows = world.database.select(TABLE, FIELDS, [("uid", "=", uid), ("status", "!=", 0)])
        self.rows: dict[int, dict[str, Any]] = {}
        for r in rows:
            row = dict(r)
            row["achieve_id"] = int(row["achieve_id"])
            for key in ("is_show", "is_get", "get_time"):
                row[key] = int(row[key])
            row["va_a_info"] = row["va_a_info"] if row["va_a_info"] not in (None, "") else []
            self.rows[row["achieve_id"]] = row
        self.earned: list[int] = []

    @property
    def points(self) -> int:
        """``calculateAchievePoint``"""
        return sum(int(_achieve(self.world, a)["score"]) for a, r in self.rows.items() if r["is_get"] == 1)

    def got(self, achieve_id: int) -> bool:
        return self.rows.get(achieve_id, {}).get("is_get") == 1

    def _save(self, achieve_id: int) -> None:
        row = self.rows[achieve_id]
        values = {k: row[k] for k in FIELDS[1:]}
        where = [("uid", "=", self.uid), ("achieve_id", "=", achieve_id)]
        if self.world.database.select_one(TABLE, ["uid"], where) is None:
            self.world.database.insert(TABLE, {"uid": self.uid, "achieve_id": achieve_id, **values, "status": 1})
        else:
            self.world.database.update(TABLE, values, where)

    def _record(self, achieve_id: int, va: Any = None) -> None:
        """``addRecordAchieve``: a row holding progress, not earned yet."""
        if achieve_id not in self.rows:
            self.rows[achieve_id] = {"achieve_id": achieve_id, "is_show": 0, "is_get": 0, "get_time": 0,
                                     "va_a_info": [] if va is None else va}

    def _add_value(self, achieve_id: int, value: int) -> int:
        """``addRecordValue``"""
        va = self.rows[achieve_id]["va_a_info"]
        va = list(va.values()) if isinstance(va, dict) else list(va or [])
        if not va:
            va = [value]
        else:
            va[0] = int(va[0]) + value
        self.rows[achieve_id]["va_a_info"] = va
        return int(va[0])

    def earn(self, achieve_id: int, show: int = 0) -> None:
        """``addAchieve`` / ``changeAchieveStat``: earned now; points, title and the points' own achievements."""
        row = self.rows.get(achieve_id) or {"achieve_id": achieve_id, "is_show": show, "va_a_info": []}
        row.update(is_get=1, get_time=int(time.time()))
        self.rows[achieve_id] = row
        self._save(achieve_id)
        self.earned.append(achieve_id)
        score = int(_achieve(self.world, achieve_id)["score"])
        title = int(_achieve(self.world, achieve_id)["title"] or 0)
        if title:
            add_title(self.world, self.uid, title)
        fields = user.get_fields(self.world, self.uid, ["achieve_point"])
        self.world.database.update(user.TABLE, {"achieve_point": int(fields["achieve_point"]) + score,
                                                "last_achieve_time": int(time.time())}, [("uid", "=", self.uid)])
        self.check(OFFER_BELLY, self.points)

    # -- the rules ------------------------------------------------------------------------------------------------
    def check(self, kind: int, value_1: int, value_2: int = 1) -> None:
        if kind in RECORD:
            self._check_record(kind, value_1)
        elif kind in RECORD_TIMES:
            self._check_record_times(kind, value_1, value_2)
        elif kind in TIMES:
            for a in _of_kind(self.world, kind):
                if not self.got(a) and value_1 == _condition(self.world, a, 0) \
                        and value_2 >= _condition(self.world, a, 1):
                    self.earn(a)
        elif kind in AT_LEAST or kind in EQUAL:
            for a in _of_kind(self.world, kind):
                target = _condition(self.world, a, 0)
                if not self.got(a) and (value_1 == target if kind in EQUAL else value_1 >= target):
                    self.earn(a)
        elif kind == HERO_ITEM_COLOR:
            self._hero_item_color(value_1)
        elif kind == CABIN_LEVEL:
            self._cabins(value_1)
        elif kind == PET_TYPE_NUM:
            self._pet_kinds()
        elif kind == HEROS_LEVEL:
            self._heroes_level(value_1)
        elif kind == ARENA_POSITION_UP:
            self._arena_climb(value_1, value_2)
        else:
            raise RpcError("fake", f"unknown achievement kind {kind}")

    def _check_record(self, kind: int, value: int) -> None:
        for a in _of_kind(self.world, kind):
            if self.got(a):
                continue
            self._record(a)
            if self._add_value(a, value) >= _condition(self.world, a, 0):
                self.earn(a)
            else:
                self._save(a)

    def _check_record_times(self, kind: int, value: int, times: int) -> None:
        for a in _of_kind(self.world, kind):
            if value != _condition(self.world, a, 0) or self.got(a):
                continue
            self._record(a)
            if self._add_value(a, times) >= _condition(self.world, a, 1):
                self.earn(a)
            else:
                self._save(a)

    def _hero_item_color(self, hid: int) -> None:
        """``checkHeroEquipColor``: at least ``condition[0]`` worn arms of quality ``condition[1]``."""
        from . import hero, item

        row = hero.get_row(self.world, hid)
        if row is None:
            return
        arming = [int(i) for i in dict((row["va_hero"] or {}).get("arming") or {}).values() if int(i or 0)]
        qualities = [int(item.attr(self.world, int(r["item_template_id"]), "item_quality"))
                     for r in item.get_many(self.world, arming).values()]
        for a in _of_kind(self.world, HERO_ITEM_COLOR):
            if not self.got(a) and sum(1 for q in qualities if q == _condition(self.world, a, 1)) \
                    >= _condition(self.world, a, 0):
                self.earn(a)

    def _cabins(self, level: int) -> None:
        """``checkCabinsLv``: every cabin of the ship at the level (in order: stops at the first one missed)."""
        from . import sailboat

        cabins = dict(sailboat.boat(self.world, self.uid)["va_boat_info"].get("cabin_id_lv") or {})
        for a in _of_kind(self.world, CABIN_LEVEL):
            if self.got(a):
                continue
            target = _condition(self.world, a, 0)
            if level < target or any(int(c["level"]) < target for c in cabins.values()):
                return
            self.earn(a)

    def _pet_kinds(self) -> None:
        """``checkPetTypeNum``: different kinds of pet owned."""
        from . import pet

        row = pet.load(self.world, self.uid, create=False)
        kinds = {int(p["tid"]) for p in dict((row or {}).get("va_pet_info") or {}).values()}
        for a in _of_kind(self.world, PET_TYPE_NUM):
            if not self.got(a) and len(kinds) >= _condition(self.world, a, 0):
                self.earn(a)

    def _heroes_level(self, level: int) -> None:
        """``checkHeroesLv``: ``condition[0]`` heroes at level ``condition[1]`` (stops at the first level not
        reached)."""
        for a in _of_kind(self.world, HEROS_LEVEL):
            if self.got(a):
                continue
            target = _condition(self.world, a, 1)
            if level < target:
                return
            count = self.world.database.conn.execute(
                "SELECT COUNT(*) FROM t_hero WHERE uid = ? AND level >= ?", (self.uid, target)).fetchone()[0]
            if count >= _condition(self.world, a, 0):
                self.earn(a)

    def _arena_climb(self, start: int, end: int) -> None:
        """``checkArenaRankUp``: places climbed in one day (the day's best start and latest end)."""
        now = int(time.time())
        for a in _of_kind(self.world, ARENA_POSITION_UP):
            if self.got(a):
                continue
            if a not in self.rows:
                self._record(a, {"s_rank": start, "e_rank": end, "time": now})
                va = self.rows[a]["va_a_info"]
            else:
                old = dict(self.rows[a]["va_a_info"] or {})
                if old and is_same_day(int(old["time"]), now=now):
                    # rpcfw's comparisons, kept as written
                    va = {"s_rank": max(int(old["s_rank"]), start),
                          "e_rank": int(old["e_rank"]) if int(old["s_rank"]) < end else end, "time": now}
                else:
                    va = {"s_rank": start, "e_rank": end, "time": now}
            if int(va["s_rank"]) - int(va["e_rank"]) >= _condition(self.world, a, 0):
                self.earn(a)
            else:
                self.rows[a]["va_a_info"] = va
                self._save(a)

    def online_time(self, kind: int, seconds: int) -> list[int] | int:
        """``checkTotalOnlineTime`` / ``checkKeepOnlineTime``: the achievements earned now, or else the seconds
        left until the next one."""
        for a in _of_kind(self.world, kind):
            if self.got(a):
                continue
            target = _condition(self.world, a, 0)
            if seconds >= target:
                self.earn(a)
            else:
                return list(self.earned) if self.earned else target - seconds
        return list(self.earned)


def _announce(world: World, uid: int, earned: list[int]) -> None:
    """Push each shown achievement to its owner and mail the titles."""
    from . import mail

    session = world.session_of(uid)
    for a in earned:
        data = _achieve(world, a)
        if int(data["hide"] or 0) == 1:
            continue
        if session is not None:
            session.values.setdefault("push.pending", []).append((PUSH_NEW, [a]))
        if data.get("msg_id"):  # ChatTemplate::sendAchievementEnd
            from . import chat_template

            chat_template.tagged(world, uid, chat_template.MSG_ACHIEVEMENT_END, "achievement_id", a)
        if int(data["title"] or 0) or int(data["item_id"] or 0) or any(
                int(data[k] or 0) for k in ("belly", "gold", "experience", "prestige")):
            mail.send_system(world, uid, MAIL_ACHIEVEMENT,
                             [{"achievement_id": a}, {"title_id": int(data["title"] or 0)}, int(data["belly"] or 0),
                              int(data["gold"] or 0), int(data["experience"] or 0), int(data["prestige"] or 0)])


def notify(world: World, uid: int, kind: int, value_1: Any, value_2: Any = 1) -> list[int]:
    """``EnAchievements::notify``: report progress; returns the achievements earned by it."""
    if kind in GUILD_KINDS:
        guild_notify(world, int(value_2), kind, int(value_1))
        return []
    value_1, value_2 = int(value_1), int(value_2)
    if kind in AT_LEAST or kind in EQUAL:  # nothing to load when no achievement of the kind can be reached
        targets = [_condition(world, a, 0) for a in _of_kind(world, kind)]
        if not any(value_1 == t if kind in EQUAL else value_1 >= t for t in targets):
            return []
    mine = Achievements(world, uid)
    mine.check(kind, value_1, value_2)
    _announce(world, uid, mine.earned)
    return mine.earned


def guild_notify(world: World, guild_id: int, kind: int, value: int) -> None:
    """``guildNotiy``: guild achievements, earned by the guild; members collect them when they next look."""
    for a in _of_kind(world, kind):
        where = [("guild_id", "=", guild_id), ("achieve_id", "=", a)]
        if world.database.select_one(GUILD_TABLE, ["guild_id"], where) is not None:
            continue
        if value >= _condition(world, a, 0):
            world.database.insert(GUILD_TABLE, {"guild_id": guild_id, "achieve_id": a, "get_time": int(time.time()),
                                                "status": 1})
            from . import guild

            for session in list(world.sessions):
                if session.uid is not None and guild.guild_id_of(world, session.uid) == guild_id:
                    asyncio.ensure_future(session.push(PUSH_NEW, [a]))


def _collect_guild(world: World, mine: Achievements) -> None:
    """``fetchGuildAchieveToUser``: a guild's achievements count for each member."""
    from . import guild

    guild_id = guild.guild_id_of(world, mine.uid)
    if not guild_id:
        return
    for row in world.database.select(GUILD_TABLE, ["achieve_id"], [("guild_id", "=", guild_id), ("status", "!=", 0)]):
        if not mine.got(int(row["achieve_id"])):
            mine.earn(int(row["achieve_id"]))


def _mine(session: Session, collect: bool = True) -> Achievements:
    mine = Achievements(session.world, _uid(session))
    if collect:
        _collect_guild(session.world, mine)
        _announce(session.world, mine.uid, [])
    return mine


def _listed(mine: Achievements) -> list[dict[str, Any]]:
    """``getAchieveList``: newest first."""
    return sorted(mine.rows.values(), key=lambda r: -r["get_time"])


def points_of(world: World, uid: int) -> int:
    """``getUserAchievePoint``"""
    return Achievements(world, uid).points


def bounty(world: World, uid: int) -> dict[str, int]:
    """``getUserBounty``: bounty points and their ``SALARY`` level."""
    points = points_of(world, uid) * BOUNTY_PER
    level = 0
    for tier in world.table("SALARY").values():
        level = int(tier["lv"])
        if int(tier["next_exp"]) > points:
            break
    return {"point": points, "lv": level}


def salary_belly(world: World, uid: int) -> int:
    """The bounty salary of ``fetchSalary``: the ``SALARY`` tier of the bounty points."""
    points = points_of(world, uid) * BOUNTY_PER
    belly = 0
    for tier in world.table("SALARY").values():
        belly = int(tier["num"])
        if int(tier["next_exp"]) > points:
            break
    return belly


def show_ids(world: World, uid: int) -> list[dict[str, int]]:
    """``getOtherShowAchieveList``: the achievements a character shows."""
    rows = world.database.select(TABLE, ["achieve_id"], [("uid", "=", uid), ("is_show", "=", 1), ("is_get", "=", 1),
                                                         ("status", "!=", 0)])
    return [{"achieve_id": int(r["achieve_id"])} for r in rows]


# -- titles ---------------------------------------------------------------------------------------------------------
def add_title(world: World, uid: int, title_id: int, status: int = 1) -> None:
    """``EnAchievements::addNewTitle`` / ``AchievementsDao::addNewTitle`` (insert or update; a renewed title starts
    its time again). A title with a ``msg`` is announced (``sendTitleGet``)."""
    if (world.table("TITLE").get(title_id) or {}).get("msg"):
        from . import chat_template

        chat_template.tagged(world, uid, chat_template.MSG_TITLE_GET, "title_id", title_id)
    where = [("uid", "=", uid), ("title_id", "=", title_id)]
    values = {"is_show": 0, "get_time": int(time.time()), "status": status}
    if world.database.select_one(TITLE_TABLE, ["uid"], where) is None:
        world.database.insert(TITLE_TABLE, {"uid": uid, "title_id": title_id, **values})
    else:
        world.database.update(TITLE_TABLE, values, where)


def _titles(world: World, uid: int, where: list[Any], expire: bool) -> list[dict[str, Any]]:
    """Titles still in date (``checkOverdue``: the character's own expired ones are marked so)."""
    titles = world.table("TITLE")
    now = int(time.time())
    kept = []
    for row in world.database.select(TITLE_TABLE, ["title_id", "is_show", "get_time"],
                                     [("uid", "=", uid), ("status", "=", 1), *where]):
        last = int((titles.get(int(row["title_id"])) or {}).get("last_time") or 0)
        if last and int(row["get_time"]) + last < now:
            if expire:
                world.database.update(TITLE_TABLE, {"status": OVER_DUE},
                                      [("uid", "=", uid), ("title_id", "=", row["title_id"])])
            continue
        kept.append({"title_id": int(row["title_id"]), "is_show": int(row["is_show"]),
                     "get_time": int(row["get_time"])})
    return kept


def shown_title(world: World, uid: int, own: bool = False) -> int:
    """``getUserTitle``: the title shown, 0 for none."""
    shown = _titles(world, uid, [("is_show", "=", 1)], expire=own)
    return shown[0]["title_id"] if shown else 0


def _update_town_title(session: Session, title_id: int) -> None:
    """``RPCContext::updateTown``: the title others see in town."""
    from . import city

    town_id = city.current_town(session)
    presence = session.world.towns.get(town_id, {}).get(_uid(session))
    if presence is not None and isinstance(getattr(presence, "info", None), dict):
        presence.info["title"] = title_id


# -- RPC ------------------------------------------------------------------------------------------------------------
@rpc("achievements.getShowAchievements")
def get_show_achievements(session: Session) -> list[dict[str, Any]]:
    return [r for r in _mine(session, collect=False).rows.values() if r["is_show"] and r["is_get"]]


@rpc("achievements.getAchievementPoints")
def get_achievement_points(session: Session) -> int:
    return _mine(session).points


@rpc("achievements.getAchievementsPointsByType")
def get_achievements_points_by_type(session: Session) -> dict[int, int]:
    points: dict[int, int] = {}
    for row in _listed(_mine(session)):
        if row["is_get"] == 1:
            data = _achieve(session.world, row["achieve_id"])
            points[int(data["major_type"])] = points.get(int(data["major_type"]), 0) + int(data["score"])
    return points


@rpc("achievements.getLatestAchievements")
def get_latest_achievements(session: Session, num: Any) -> list[dict[str, Any]]:
    if int(num) <= 0:
        raise RpcError("fake", f"bad number {num}")
    hidden = {int(v) for v in _values(session.world.table("OPEN_PRIZE").get("achieve_list"))}
    got = [r for r in _listed(_mine(session)) if r["is_get"] == 1 and r["achieve_id"] not in hidden]
    return got[: int(num)]


@rpc("achievements.getAchievementsByIDs")
def get_achievements_by_ids(session: Session, achieve_ids: Any) -> list[dict[str, Any]]:
    mine = _mine(session)
    return [mine.rows[int(a)] for a in _values(achieve_ids) if int(a) in mine.rows]


@rpc("achievements.getLastOnlineAchievements")
def get_last_online_achievements(session: Session) -> list[int] | int:
    """Total online time: achievements earned now, or the seconds until the next one."""
    world, uid = session.world, _uid(session)
    accum = int(user.get_fields(world, uid, ["online_accum_time"])["online_accum_time"])
    seconds = int(time.time()) - int(session.values.get("global.login_time") or time.time()) + accum
    mine = Achievements(world, uid)
    result = mine.online_time(TOTAL_ONLINE_TIME, seconds)
    _announce(world, uid, mine.earned)
    return result


@rpc("achievements.getKeepOnlineAchievements")
def get_keep_online_achievements(session: Session) -> list[int] | int:
    """Time online since this login: achievements earned now, or the seconds until the next one."""
    world, uid = session.world, _uid(session)
    seconds = int(time.time()) - int(session.values.get("global.login_time") or time.time())
    mine = Achievements(world, uid)
    result = mine.online_time(KEEP_ONLINE_TIME, seconds)
    _announce(world, uid, mine.earned)
    return result


def get_show_name(session: Session) -> list[dict[str, Any]]:
    return _titles(session.world, _uid(session), [("is_show", "=", 1)], expire=True)


@rpc("achievements.getNameList")
def get_name_list(session: Session) -> list[dict[str, Any]]:
    return _titles(session.world, _uid(session), [], expire=True)


@rpc("achievements.delShowAchievements")
def del_show_achievements(session: Session, achieve_id: Any) -> str:
    mine = _mine(session)
    if int(achieve_id) not in mine.rows:
        raise RpcError("fake", f"no achievement {achieve_id}")
    mine.rows[int(achieve_id)]["is_show"] = 0
    mine._save(int(achieve_id))
    return "ok"


@rpc("achievements.setShowAchievements")
def set_show_achievements(session: Session, achieve_id: Any) -> str:
    mine = _mine(session)
    if int(achieve_id) not in mine.rows:
        raise RpcError("fake", f"no achievement {achieve_id}")
    if sum(1 for r in mine.rows.values() if r["is_show"] and r["is_get"]) >= TOTAL_SHOW:
        raise RpcError("fake", "eight achievements are shown already")
    mine.rows[int(achieve_id)]["is_show"] = 1
    mine._save(int(achieve_id))
    return "ok"


def _hide_titles(session: Session) -> None:
    world, uid = session.world, _uid(session)
    world.database.update(TITLE_TABLE, {"is_show": 0}, [("uid", "=", uid), ("is_show", "=", 1)])
    _update_town_title(session, 0)


@rpc("achievements.delShowName")
def del_show_name(session: Session) -> str:
    _hide_titles(session)
    return "ok"


@rpc("achievements.setShowName")
def set_show_name(session: Session, title_id: Any) -> str:
    world, uid, title_id = session.world, _uid(session), int(title_id)
    _hide_titles(session)
    if not _titles(world, uid, [("title_id", "=", title_id)], expire=True):
        return "err"
    world.database.update(TITLE_TABLE, {"is_show": 1}, [("uid", "=", uid), ("title_id", "=", title_id)])
    _update_town_title(session, title_id)
    return "ok"


@rpc("achievements.setUserShowTitleID")
def set_user_show_title_id(session: Session, title_id: Any = None) -> str:
    """rpcfw: does nothing."""
    return "ok"


@rpc("achievements.fetchSalary")
def fetch_salary(session: Session) -> str:
    """The daily bounty salary."""
    world, uid = session.world, _uid(session)
    if is_same_day(int(user.get_fields(world, uid, ["last_salary_time"])["last_salary_time"]), REFRESH_TIME):
        return "err"
    world.database.update(user.TABLE, {"last_salary_time": int(time.time())}, [("uid", "=", uid)])
    user.add_resource(world, uid, "belly_num", salary_belly(world, uid))
    active.add_times(world, uid, active.SALARY)
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_SALARY)
    return "ok"


@rpc("achievements.getPrizeStatus")
def get_prize_status(session: Session) -> str:
    """No opening prizes on this server (rpcfw with ``GameConf::$NO_OPEN_PRIZE``)."""
    return "err"


@rpc("achievements.fetchPrize")
def fetch_prize(session: Session, prize_id: Any) -> str:
    return "err"
