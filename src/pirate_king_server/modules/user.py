"""``user`` module: account login and character selection (``rpcfw/module/user``)."""

from __future__ import annotations

import logging
import random
import re
import sqlite3
import time
from typing import Any

from ..rpc import Access, RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import achievements, arena, city, dress, formation, guild, hero, ride, soul, switch

log = logging.getLogger(__name__)

TABLE = "t_user"
RANDOM_NAME_TABLE = "t_random_name"

# -- UserConf (rpcfw/conf/User.cfg.php, as shipped in this repack) ----------------------------------------------------
PID_MAX_RETAIN = 10
MAX_USER_NUM = 1
MAX_USER_NAME_LEN = 15
MIN_USER_NAME_LEN = 1
NUM_RANDOM_NAME = 20
RANDOM_NAME_OFFSET = 1000
#: utid -> (gender, master hero htid)
USER_INFO = {1: (0, 11002), 2: (1, 11001), 3: (1, 11003), 4: (0, 11006), 5: (0, 11005), 6: (1, 11004)}
INIT_ALL_HERO = [10062, 10024, 10021, 10066]
INIT_RECRUIT_HERO: list[int] = []
INIT_MASTER_HERO_LEVEL = 1
INIT_EXPERIENCE = 10_000_000
INIT_FOOD = 0
INIT_BELLY = 100_000_000
INIT_GOLD = 500_000  # 🧪 the repack (UserConf::INIT_GOLD) gave 100,000,000; lowered at the player's request
INIT_VIP = 9
INIT_PRESTIGE = 4_000_000
INIT_EXECUTION = 1_800_000_000
INIT_GROUP_ID = 0
INIT_ATK_VALUE = 50
DEFAULT_GEM_EXP = 0
DEFAULT_VISIBLE_TYPE = 3
SHOW_DRESS = 1
DEFAULT_MSG = "欢迎来到《热血海贼王》，祝您游戏愉快！"
VISIBLE_COUNT = [0, 30, 60, 100, 10000, 15]
LOGIN_DATE_NUM = 15
NUM_HERIAGE_GOODWILL = 1
BELLY_MAX = 2_000_000_000
EXPERIENCE_MAX = 2_000_000_000
GOLD_MAX = 214_748_364
PRESTIGE_MAX = 2_000_000_000
FOOD_MAX = 214_748_364
BLOOD_PACKAGE_MAX = 2_099_999_999
#: The caps of ``OtherUserObj::addBelly`` & co., per ``t_user`` column. 🧪 rpcfw did not cap gold and prestige: the
#: client keeps prestige (and in places gold) in a 32-bit ``int``, so past 2,147,483,647 they showed negative. Both
#: are capped at 2,000,000,000 like belly and experience.
RESOURCE_MAX = {
    "belly_num": BELLY_MAX, "experience_num": EXPERIENCE_MAX, "food_num": FOOD_MAX,
    "blood_package": BLOOD_PACKAGE_MAX, "gold_num": 2_000_000_000, "prestige_num": PRESTIGE_MAX,
}

#: ``UserDef::$USER_FIELDS`` without the ones ``User::getUser`` removes before answering.
GET_USER_FIELDS = [
    "uid", "create_time", "uname", "utid", "birthday", "group_id", "guild_id", "cur_execution", "execution_time",
    "last_buy_execution_time", "last_date_buy_execution_num", "cur_formation", "fight_cdtime", "protect_cdtime",
    "atk_value", "vip", "recruit_num", "watch_num", "belly_num", "gold_num", "reward_point", "gift_cash",
    "prestige_num", "experience_num", "food_num", "blood_package", "last_town_id", "last_salary_time",
    "copy_execution", "vassal_execution", "attack_execution", "resource_execution", "online_accum_time",
    "ban_chat_time", "va_user", "gem_exp", "show_dress",
]


# -- UserDef --------------------------------------------------------------------------------------------------------
class Status:
    DELETED = 0
    ONLINE = 1
    OFFLINE = 2
    SUSPEND = 3
    BAN = 4


class LastPlace:
    TOWN = 1
    CLUB = 2
    BOSS = 3
    ABYSS = 4


DTIME_NOT_DEL = 1893427200
RANDOM_NAME_OK = 0
RANDOM_NAME_USED = 1

#: ``Util::checkName``: characters a name may not contain.
_INVALID_NAME_CHARS = re.compile(r"[`!@#$%^&*()\-+={}\[\]\\|:;'\"<>,./? \t]")


def _parse_pid(raw: Any) -> int | None:
    """The account id the launcher page passes as ``flashvars.pid``.

    The official platform sent it DES-encrypted (``BabelCrypt::encryptNumber``); this repack's portal passes the
    plain account id from ``?sid=``, which rpcfw in DEBUG mode accepts through its ``intval`` fallback.
    """
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float) and raw.is_integer():
        return int(raw)
    if isinstance(raw, str) and raw.strip().isdigit():
        return int(raw.strip())
    return None


#: ``net/portal``'s account table and link keys (``secrets.token_urlsafe(18)``)
WEB_ACCOUNT_TABLE = "t_web_account"
_LINK_KEY = re.compile(r"[A-Za-z0-9_-]{24}")


def _login_pid(world: World, raw: Any) -> int | None:
    """The account a login is for. With the website (its account table exists), only an account's link key logs in
    (the Play page puts it in ``flashvars.pid``): a plain number would be a save anyone could open, and every player
    typing the same number shared one. Without the website, a plain number is the account, as in DEBUG-mode rpcfw."""
    if world.db is None:
        return _parse_pid(raw)
    try:
        if isinstance(raw, str) and _LINK_KEY.fullmatch(raw.strip()):
            row = world.database.conn.execute(f"SELECT id FROM {WEB_ACCOUNT_TABLE} WHERE link_key = ?",
                                              (raw.strip(),)).fetchone()
            return int(row[0]) if row else None
        world.database.conn.execute(f"SELECT 1 FROM {WEB_ACCOUNT_TABLE} LIMIT 1")
        return None  # the website is in use: only link keys log in
    except sqlite3.OperationalError:  # no website (no account table)
        return _parse_pid(raw)


def _require_pid(session: Session) -> int:
    pid = session.pid
    if pid is None:
        raise RpcError("fake", "no pid in session")
    return pid


def _alive(now: int) -> list[tuple[str, str, Any]]:
    return [("status", "!=", Status.DELETED), ("dtime", ">", now)]


def check_name(world: World, name: str) -> str:
    """``Util::checkName``: ``ok``, ``invalid_char`` or ``sensitive_word``."""
    if _INVALID_NAME_CHARS.search(name):
        return "invalid_char"
    if world.word_filter is not None and world.word_filter.contains(name):
        return "sensitive_word"
    return "ok"


def _set_random_name_status(world: World, name: str, status: int) -> int:
    return world.database.update(RANDOM_NAME_TABLE, {"status": status}, [("name", "==", name)])


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("user.login", Access.ANYONE)
def login(session: Session, req: Any = None) -> str:
    """``User::login``: bind the connection to an account. Returns ``ok``, ``full``, ``timeout`` or ``fail``."""
    if session.world.online > session.world.max_online:
        return "full"
    if isinstance(req, dict):
        pid = _login_pid(session.world, req.get("pid"))
        ptype = req.get("ptype", 0)
    else:
        pid, ptype = _login_pid(session.world, req), 0
    if not pid:
        return "fail"
    if pid <= PID_MAX_RETAIN:
        raise RpcError("fake", f"pid {pid} is reserved")
    session.values["global.pid"] = pid
    session.values["global.userType"] = int(ptype) if isinstance(ptype, (int, float)) else 0
    if isinstance(req, dict) and "qid" in req:
        session.values["global.qid"] = req["qid"]
    return "ok"


@rpc("user.getUsers", Access.CONNECTED)
def get_users(session: Session) -> list[dict[str, Any]]:
    """``User::getUsers`` + ``UserLogic::getUsers``: the account's characters, for the select screen."""
    world = session.world
    pid = _require_pid(session)
    now = int(time.time())
    fields = ["uid", "utid", "uname", "master_hid", "dtime", "last_place_type", "last_place_data", "last_town_id",
              "last_xy"]
    users = world.database.select(TABLE, fields, [("pid", "=", pid), *_alive(now)])
    masters = hero.get_heroes(world, [u["master_hid"] for u in users], ["level"])

    result = []
    for user in users:
        x, y = city.split_xy(user.pop("last_xy"))
        place = user["last_place_type"]
        if place == city.TownType.GUILD_CLUB:
            town_id = city.GUILD_TOWN_ID
        elif place in (city.TownType.BOSS_TOWN,):
            town_id = user["last_place_data"]
        elif place in (city.TownType.NORMAL_TOWN, city.TownType.ABYSS_TOWN):
            town_id = user["last_town_id"]
        else:
            raise RpcError("inter", f"invalid place type {place}")
        if not city.is_valid_coordinate(world, town_id, x, y):
            x, y = city.birth_coordinate(world, town_id)
        user["last_x"], user["last_y"] = x, y

        if user["dtime"] == DTIME_NOT_DEL:
            user["dtime"] = 0
        user["level"] = masters.get(user["master_hid"], {}).get("level", 1)
        del user["master_hid"]
        user.update(guild.login_info(world, user["uid"]))
        # EnAchievements::getUserTitle
        user["title"] = user["show_title_id"] = achievements.shown_title(world, user["uid"], own=True)
        if user["last_place_type"] == LastPlace.BOSS:  # back to town once the boss is over (Boss::canEnter)
            from . import boss

            boss_id = int(user["last_place_data"])
            if not (boss.is_boss_town(world, boss_id) and boss.is_boss_time(world, boss_id)
                    and boss.boss(world, boss_id)["hp"] > 0):
                user["last_place_type"] = LastPlace.TOWN
        result.append(user)
    return result


@rpc("user.getRandomName", Access.CONNECTED)
def get_random_name(session: Session, num: Any, gender: Any = 0) -> list[dict[str, str]]:
    """``UserLogic::getRandomName``: up to 20 unused names of a gender, from a random offset."""
    count = min(int(num), NUM_RANDOM_NAME)
    offset = random.randint(0, RANDOM_NAME_OFFSET)
    rows = session.world.database.select(
        RANDOM_NAME_TABLE, ["name"], [("gender", "=", int(gender)), ("status", "=", RANDOM_NAME_OK)],
        limit=count, offset=offset,
    )
    return [{"name": r["name"]} for r in rows]


@rpc("user.createUser", Access.CONNECTED)
def create_user(session: Session, utid: Any, uname: Any) -> str:
    """``User::createUser`` + ``UserLogic::createUser``. Returns ``ok``, ``name_used``, ``invalid_char`` or
    ``sensitive_word``."""
    world = session.world
    db = world.database
    pid = _require_pid(session)
    uname = str(uname)
    utid = int(utid)

    checked = check_name(world, uname)
    if checked != "ok":
        _set_random_name_status(world, uname, RANDOM_NAME_USED)
        return checked
    if not MIN_USER_NAME_LEN <= len(uname) <= MAX_USER_NAME_LEN:
        raise RpcError("fake", f"bad name length {len(uname)}")
    if utid not in USER_INFO:
        raise RpcError("fake", f"invalid utid {utid}")
    now = int(time.time())
    if db.count(TABLE, [("pid", "=", pid), *_alive(now)]) >= MAX_USER_NUM:
        raise RpcError("fake", "too many characters")

    try:
        uid = insert_character(world, pid, utid, uname)
    except Exception:
        # rpcfw answers name_used for any failure here as well.
        log.exception("pid %d: creating %r failed", pid, uname)
        return "name_used"
    if uid is None:
        _set_random_name_status(world, uname, RANDOM_NAME_USED)
        return "name_used"
    log.info("pid %d created character %s (uid %d, utid %d)", pid, uname, uid, utid)
    return "ok"


#: ``UserConf::SUSPEND_DAY``: how long a deleted character can still be taken back (about a minute)
SUSPEND_DAY = 0.000694


@rpc("user.delUser", Access.CONNECTED)
def del_user(session: Session, uid: Any) -> str:
    """``UserLogic::delUser``: the account's character is put aside (``SUSPEND``) and gone for good after
    ``SUSPEND_DAY`` (rpcfw's ``user.clearUser`` timer; here the character list leaves out a character whose ``dtime``
    has passed, as rpcfw's did). The client of this version has no button for it."""
    db = session.world.database
    pid = _require_pid(session)
    now = int(time.time())
    user = db.select_one(TABLE, ["status"], [("uid", "=", int(uid)), ("pid", "=", pid), *_alive(now)])
    if user is None or user["status"] not in (Status.OFFLINE, Status.ONLINE):
        return "fake"
    if session.uid == int(uid):
        return "fail"  # 🧪 not the character playing now
    dtime = now + int(SUSPEND_DAY * 86400)
    db.update(TABLE, {"status": Status.SUSPEND, "dtime": dtime, "tid": 0}, [("uid", "=", int(uid))])
    return "ok"


@rpc("user.cancelDel", Access.CONNECTED)
def cancel_del(session: Session, uid: Any) -> str:
    """``UserLogic::cancelDel``: takes a deleted character back while it is put aside. 🧪 Its ``dtime`` goes back
    to "never" (rpcfw set 0, which would have hidden the character for good)."""
    db = session.world.database
    _require_pid(session)
    user = db.select_one(TABLE, ["status", "tid"], [("uid", "=", int(uid)), *_alive(int(time.time()))])
    status = user["status"] if user else Status.DELETED
    if status == Status.SUSPEND:
        db.update(TABLE, {"status": Status.OFFLINE, "dtime": DTIME_NOT_DEL, "tid": 0}, [("uid", "=", int(uid))])
        return "ok"
    if status == Status.DELETED:
        return "user_not_found"
    if status in (Status.ONLINE, Status.OFFLINE):
        return "ok"
    return "fail"


@rpc("user.userLogin", Access.CONNECTED)
def user_login(session: Session, uid: Any) -> str:
    """``User::userLogin`` + ``UserLogic::userLogin``. Returns ``ok``, ``fail`` or ``ban:<time>:<msg>``."""
    world = session.world
    db = world.database
    uid = int(uid)
    pid = _require_pid(session)
    now = int(time.time())

    other = world.session_of(uid)
    if other is not None and other is not session:
        # rpcfw retried until the old connection was gone; here the old connection is dropped instead.
        log.info("uid %d logged in again from %s; dropping %s", uid, session.peer, other.peer)
        other.values.pop("global.uid", None)
        other.close()

    user = db.select_one(TABLE, None, [("uid", "=", uid), ("pid", "=", pid), *_alive(now)])
    if user is None:
        raise RpcError("close", f"user {uid} not found for pid {pid}")
    va_user = user["va_user"] if isinstance(user["va_user"], dict) else {}
    if user["status"] == Status.BAN:
        ban = va_user.get("ban") or {}
        if int(ban.get("time", 0)) > now:
            return f"ban:{ban.get('time')}:{ban.get('msg', '')}"
    if user["status"] not in (Status.ONLINE, Status.OFFLINE, Status.BAN):
        return "fail"

    session.values.update({
        "global.uid": uid,
        "global.uname": user["uname"],
        "global.last_login_time": user["last_login_time"],
        "global.login_time": now,
        "global.utid": user["utid"],
        "global.group_id": user["group_id"],
        "global.visibleCount": VISIBLE_COUNT[user["visible_type"]],
    })
    # 🧪 Experience already past the next level (the main characters' table now follows the client's lower one,
    # content/client_exp.py) levels up now, not at the next gain.
    master_row = hero.master_row(world, uid)
    hero.add_exp(world, master_row, 0, int(master_row["level"]))
    master = hero.get_heroes(world, [user["master_hid"]], ["level"]).get(user["master_hid"], {})
    session.values["global.level"] = master.get("level", 1)

    if int(user["last_login_time"]) == 0:
        _first_login(world, uid)
    switch.repair(world, uid)
    from . import auto_atk, boss, groupwar, npcresource, olympic, port, reward, reward_gift, treasure, world_resource

    treasure.on_login(world, uid)  # TreasureLogic::fixTreasure: land an overdue treasure ship
    guild.on_login(world, uid, session, int(user["last_login_time"]))  # GuildLogic::initGuild
    guild.banquet_due(world, uid)  # 🧪 a banquet reward whose timer was lost
    port.expire_held(world, uid)  # rpcfw's dueResource timer tasks: points whose time ran out while away
    auto_atk.on_login(session)  # wins of the campaign auto-battle due while away, before stamina regenerates
    current_execution(world, uid)  # calcExecution
    extra_execution(world, uid)  # free tokens and a full blood package after each reset time
    reward_gift.login(world, uid)  # RewardGiftLogic::login: the online-time gift starts timing
    reward.sprfest_login(world, uid)  # SpringFestivalWelfareLogic::login: a login day
    npcresource.run_due(world, session)  # 🧪 the mines' timers go on after a server restart
    olympic.run_due(world)  # 🧪 the Olympics' daily jobs (rpcfw's crontab) and their timer
    boss.run_due(world)  # 🧪 the bots of rounds ended while nobody called the boss
    groupwar.run_due(world)  # 🧪 the camp war's halves (rpcfw's crontab) and their timer
    world_resource.run_due(world)  # 🧪 the guild resource battles' timers (rpcfw's TimerTask, crontab)
    world_resource.chat_for_login(world, uid)  # chatBattle4UserLogin
    from . import arena

    arena.run_due(world)  # 🧪 the arena's reward rounds (rpcfw's crontab) and their timer
    _init_va_user(va_user, now)
    login_dates = [d for d in va_user.get("login_date", []) if isinstance(d, int)]
    today = int(time.strftime("%Y%m%d", time.localtime(now)))
    if today not in login_dates:
        login_dates = (login_dates + [today])[-LOGIN_DATE_NUM:]
    va_user["login_date"] = login_dates
    db.update(TABLE, {"status": Status.ONLINE, "last_login_time": now, "va_user": va_user}, [("uid", "=", uid)])
    session.on_close.append(_logoff)
    from . import friend

    friend.notify(session, Status.ONLINE)  # FriendLogic::loginNotify
    log.info("uid %d (%s) logged in", uid, user["uname"])
    return "ok"


def insert_character(world: World, pid: int, utid: int, uname: str, values: dict[str, Any] | None = None,
                     master_level: int = INIT_MASTER_HERO_LEVEL) -> int | None:
    """``UserLogic::createUser``'s rows: the character (``values`` overriding the starting columns), its main
    character hero and first formation. Returns the uid, or None when the name is taken."""
    db = world.database
    now = int(time.time())
    x, y = city.birth_coordinate(world, city.DEFAULT_TOWN_ID)
    # Execution (stamina) regenerates on the half hour; it counts from the start of the current hour.
    execution_time = int(time.mktime(time.localtime(now)[:4] + (0, 0) + time.localtime(now)[6:]))
    va_user: dict[str, Any] = {"heroes": list(INIT_ALL_HERO), "state": {}, "recruit_hero_order": [], "login_date": []}
    user: dict[str, Any] = {
        "uname": uname, "pid": pid, "utid": utid, "status": Status.OFFLINE, "dtime": DTIME_NOT_DEL,
        "create_time": now, "tid": 0, "birthday": 0, "master_hid": 0, "group_id": INIT_GROUP_ID, "guild_id": 0,
        "cur_execution": INIT_EXECUTION, "execution_time": execution_time, "last_buy_execution_time": 0,
        "last_date_buy_execution_num": 0, "fight_cdtime": 0, "protect_cdtime": 0, "protect_cdtime_base": 0,
        "atk_value": INIT_ATK_VALUE, "cur_formation": formation.INIT_FORMATION_ID, "vip": INIT_VIP,
        "recruit_num": 0, "watch_num": 0, "belly_num": INIT_BELLY, "gold_num": INIT_GOLD, "reward_point": 0,
        "gift_cash": 0, "prestige_num": INIT_PRESTIGE, "experience_num": INIT_EXPERIENCE, "food_num": INIT_FOOD,
        "blood_package": 0, "last_place_type": LastPlace.TOWN, "last_xy": city.combine_xy(x, y),
        "last_town_id": city.DEFAULT_TOWN_ID, "last_salary_time": 0, "copy_id": 0, "last_copy_time": 0,
        "copy_execution": 0, "copy_execution_time": 0, "achieve_point": 0, "last_achieve_time": 0,
        "last_login_time": 0, "online_accum_time": 0, "ban_chat_time": 0, "last_place_data": 0, "mute": 0,
        "gem_exp": DEFAULT_GEM_EXP, "visible_type": DEFAULT_VISIBLE_TYPE, "show_dress": SHOW_DRESS,
        "msg": DEFAULT_MSG, "va_user": va_user, **(values or {}),
    }
    uid = db.next_id("uid")
    user["uid"] = uid
    with db.transaction():
        if db.insert(TABLE, user, ignore=True) != 1:
            return None
        htid = USER_INFO[utid][1]
        master_hid = hero.recruit_for_init(world, uid, htid, {"level": master_level})
        va_user["heroes"].append(htid)
        va_user["recruit_hero_order"].append(master_hid)
        for extra in INIT_RECRUIT_HERO:
            va_user["recruit_hero_order"].append(hero.recruit_for_init(world, uid, extra))
        db.update(TABLE, {"va_user": va_user, "master_hid": master_hid}, [("uid", "=", uid)])
        _set_random_name_status(world, uname, RANDOM_NAME_USED)
        formation.add_new_formation(world, uid, formation.INIT_FORMATION_ID, master_hid)
    return uid


def _first_login(world: World, uid: int) -> None:
    """``User::userLogin`` on the first login: heroes at full health, clothes on the main character (``addArming``,
    straight onto the hero without passing through the bag) and the first quest."""
    from . import item, task

    for row in hero.recruited(world, uid).values():
        row["curHp"] = hero.max_hp(world, row)
        hero.save(world, row)
    master = hero.master_row(world, uid)
    (clothes,) = item.add(world, task.INIT_CLOTHING_TID)
    if hero._set_slot(world, master, "arming", hero.ARMING_CLOTHING_POSITION, clothes):
        master["curHp"] = hero.max_hp(world, master)
        hero.save(world, master)
    task.accept_first_task(world, uid)


def _logoff(session: Session) -> None:
    """``UserLogic::userLogoff``: status and where the character stands (its town and position, or the last town
    it was in at its birth point). In the guild club or a boss scene, that place is kept (``LAST_PLACE_CLUB`` /
    ``LAST_PLACE_BOSS``) with the town it was entered from; an abyss run ends on logging off (``abysscopy``)."""
    uid = session.uid
    if uid is None or session.world.db is None:
        return
    world = session.world
    where = city.position(session)
    city.leave(session)
    fields: dict[str, Any] = {"status": Status.OFFLINE, "last_place_type": LastPlace.TOWN}
    here = where[0] if where is not None else 0
    login_time = int(session.values.get("global.login_time") or 0)
    if login_time:  # getOnlineAccumTime
        accum = int(get_fields(world, uid, ["online_accum_time"])["online_accum_time"])
        fields["online_accum_time"] = accum + max(0, int(time.time()) - login_time)
    if where is not None and where[0] in world.table("TOWN") and where[0] not in world.table("BOSS"):
        town_id, x, y = where
    elif here and (city.is_guild_club(here) or here in world.table("BOSS")):  # the club or a boss scene
        town_id = int(session.values.get(city.SESSION_LAST_TOWN) or 0) or int(
            get_fields(world, uid, ["last_town_id"])["last_town_id"]) or city.DEFAULT_TOWN_ID
        fields["last_place_type"] = LastPlace.CLUB if city.is_guild_club(here) else LastPlace.BOSS
        if fields["last_place_type"] == LastPlace.BOSS:
            fields["last_place_data"] = here
        x, y = city.split_xy(int(get_fields(world, uid, ["last_xy"])["last_xy"]))  # the position is kept
    else:
        town_id = int(session.values.get(city.SESSION_LAST_TOWN) or 0)
        if not town_id:
            town_id = int(get_fields(world, uid, ["last_town_id"])["last_town_id"]) or city.DEFAULT_TOWN_ID
        x, y = city.birth_coordinate(world, town_id)
    fields["last_town_id"] = town_id
    fields["last_xy"] = city.combine_xy(x, y)
    world.database.update(TABLE, fields, [("uid", "=", uid)])
    from . import friend, reward_gift, status

    status.holidays_logoff(world, uid)  # RewardHolidaysLogic::logoff
    friend.notify(session, Status.OFFLINE)  # FriendLogic::logoffNotify
    reward_gift.logoff(world, uid)  # RewardGiftLogic::logoff


def _init_va_user(va_user: dict[str, Any], now: int) -> None:
    """What ``UserObj`` fills in when it loads a character: the goodwill counters (reset every game day,
    ``resetGoodwill``) and the faction-transfer counters (``OtherUserObj::__construct``)."""
    goodwill = va_user.setdefault("goodwill", {})
    if not is_same_day(int(goodwill.get("time", 0)), now=now):
        goodwill.update({"num_by_gold": 0, "time": now, "num_free": 0})
    va_user.setdefault("group_info", {"free_transfer": 0, "gold_transfer": 0})


def add_resource(world: World, uid: int, column: str, amount: int) -> bool:
    """``addBelly`` / ``addGold`` / ``addExperience`` / ``addPrestige`` / ``addFood`` / ``addBloodPackage`` /
    ``addExecution`` (``sub*`` with a negative amount). Returns False, changing nothing, when the result would be
    negative (rpcfw clamped to 0 and returned false; every caller then abandons the request, so nothing was saved).
    Gains are capped at the column's maximum.

    Execution and the blood package have their own functions below (``add_execution``, ``add_blood_package``).
    Spending gold counts for the daily task (``UserObj::addGold`` → ``EnDaytask::costGold``).
    """
    db = world.database
    row = db.select_one(TABLE, [column], [("uid", "=", uid)])
    if row is None:
        raise RpcError("sys", f"user {uid} not found")
    value = int(row[column]) + int(amount)
    if value < 0:
        return False
    cap = RESOURCE_MAX.get(column)
    if column == "blood_package" and cap is not None and value > cap:
        raise RpcError("fake", "blood package over its maximum")
    if cap is not None and amount > 0:
        value = min(value, max(cap, int(row[column])))  # a gain never passes the cap (nor lowers what is over it)
    db.update(TABLE, {column: value}, [("uid", "=", uid)])
    kind = {"belly_num": achievements.MAX_BELLY, "prestige_num": achievements.MAX_PRESTIGE,
            "experience_num": achievements.MAX_EXPERIENCE}.get(column)
    if kind is not None and amount:  # UserObj::update
        achievements.notify(world, uid, kind, value)
    if column == "prestige_num" and amount:  # UserObj::update: TaskNotify::userPrestigeChange
        from . import task

        task.notify_level_change(world, uid)
    if column == "gold_num" and amount < 0:
        from . import daytask

        daytask.notify(world, uid, daytask.COST_GOLD)
        _sum_spend_gold(world, uid, -int(amount))
    return True


def _sum_spend_gold(world: World, uid: int, gold: int) -> None:
    """``UserObj::sumSpendGold``: gold spent per day (``va_user.spend_gold``, ``YYYYMMDD`` -> gold)."""
    va = get_fields(world, uid, ["va_user"])["va_user"]
    va = dict(va) if isinstance(va, dict) else {}
    today = time.strftime("%Y%m%d")
    spent = {str(k): int(v) for k, v in dict(va.get("spend_gold") or {}).items()}
    spent[today] = spent.get(today, 0) + gold
    va["spend_gold"] = spent
    world.database.update(TABLE, {"va_user": va}, [("uid", "=", uid)])


def spent_gold_since(world: World, uid: int, day: str) -> int:
    """``Spend::getSpendGold``: the gold spent from ``day`` (``YYYYMMDD``) on."""
    va = get_fields(world, uid, ["va_user"])["va_user"]
    spent = dict(va.get("spend_gold") or {}) if isinstance(va, dict) else {}
    return sum(int(v) for k, v in spent.items() if str(k) >= day)


#: ``MailTemplateID::VIP_UP``
MAIL_VIP_UP = 1301


def add_gold_for_pay(world: World, uid: int, gold: int, order_id: str = "") -> int:
    """``User::addGold4BBpay`` (``User4BBpayDao::update``): a top-up. Adds the gold, sets the VIP level from the sum of
    every top-up (``VIP.total_cost``), keeps the order in ``t_bbpay_gold``, tells the client if the character is
    online, and announces a VIP rise (chat and mail). Returns the new VIP level. Gold past the 2,000,000,000 cap
    is refused (``RpcError``) before anything changes. The website's exchange page uses it (``net/portal``)."""
    if gold <= 0:
        raise RpcError("fake", "top-up gold must be positive")
    row = world.database.select_one(TABLE, ["gold_num", "vip"], [("uid", "=", uid)])
    if row is None:
        raise RpcError("sys", f"user {uid} not found")
    total = int(row["gold_num"]) + gold
    if total > RESOURCE_MAX["gold_num"]:
        raise RpcError("fake", "gold would pass its cap")
    charged = world.database.conn.execute("SELECT SUM(gold_num) FROM t_bbpay_gold WHERE uid = ?",
                                          (uid,)).fetchone()[0]
    charged = int(charged or 0) + gold
    vip = 0
    for entry in world.table("VIP").values():
        if int(entry["total_cost"]) > charged:
            break
        vip = int(entry["vip_lv"])
    old_vip = int(row["vip"])
    vip = max(vip, old_vip)  # 🧪 never lowers a VIP level set otherwise (the GM tool); rpcfw overwrote it
    now = int(time.time())
    with world.database.transaction():
        world.database.update(TABLE, {"gold_num": total, "vip": vip}, [("uid", "=", uid)])
        world.database.insert("t_bbpay_gold", {
            "order_id": order_id or f"{now}{uid}{random.randint(10, 99)}", "uid": uid, "gold_num": gold,
            "gold_ext": 0, "status": 1, "mtime": now, "level": master_level(world, uid), "order_type": 0})
    session = world.session_of(uid)
    if session is not None:
        city._send(session, session, "re.user.updateUser", {"gold_num": total, "vip": vip, "charge_gold": charged})
        from . import status

        city._send(session, session, "re.user.isGetPayReward", status.pay_reward(world, uid))
    if vip > old_vip:
        from . import chat_template, mail

        chat_template.vip_level_up(world, uid, vip, banner=False)
        chat_template.vip_level_up(world, uid, vip, banner=True)
        mail.send_system(world, uid, MAIL_VIP_UP, [vip])
    return vip


def get_fields(world: World, uid: int, fields: list[str]) -> dict[str, Any]:
    row = world.database.select_one(TABLE, fields, [("uid", "=", uid)])
    if row is None:
        raise RpcError("sys", f"user {uid} not found")
    return row


def master_level(world: World, uid: int) -> int:
    """``getLevel``: the character's level is its master hero's."""
    row = get_fields(world, uid, ["master_hid"])
    heroes = hero.get_heroes(world, [row["master_hid"]], ["level"])
    return int(heroes.get(row["master_hid"], {}).get("level", 1))


def _master_dress_template(world: World, master_hid: int) -> dict[int, dict[str, int]]:
    """``HeroObj::getDressTemplate``: ``{pos: {"template_id": ...}}`` for the dressed slots of the master hero."""
    row = world.database.select_one("t_hero", ["va_hero"], [("hid", "=", master_hid)])
    slots = (row or {}).get("va_hero", {}).get("dress", {}) if row else {}
    result: dict[int, dict[str, int]] = {}
    for pos, item_id in (slots.items() if isinstance(slots, dict) else enumerate(slots)):
        if item_id:
            item = world.database.select_one(
                "t_item", ["item_template_id"], [("item_id", "=", int(item_id)), ("item_deleted", "=", 0)]
            )
            if item is not None:
                result[int(pos)] = {"template_id": int(item["item_template_id"])}
    return result


@rpc("user.getUser")
def get_user(session: Session) -> dict[str, Any]:
    """``User::getUser``: the character's own record, as the client's ``UserData`` reads it."""
    from . import practice

    world, uid = session.world, session.uid
    assert uid is not None
    db = world.database
    current_execution(world, uid)  # getUserInfo regenerates the execution first
    row = db.select_one(TABLE, [*GET_USER_FIELDS, "master_hid"], [("uid", "=", uid)])
    if row is None:
        raise RpcError("sys", f"user {uid} not found")
    info: dict[str, Any] = dict(row)
    master_hid = info.pop("master_hid")

    info["today_buy_execution_num"] = (
        info["last_date_buy_execution_num"] if is_same_day(info["last_buy_execution_time"]) else 0
    )
    del info["last_buy_execution_time"], info["last_date_buy_execution_num"]
    info["group_id"] = int(info["group_id"])

    info["guild_name"] = ""
    if info["guild_id"]:
        guild_row = db.select_one("t_guild", ["name"], [("guild_id", "=", info["guild_id"])])
        info["guild_name"] = guild_row["name"] if guild_row else ""
    info["title"] = achievements.shown_title(world, uid, own=True)  # AchievementsLogic::getShowName
    info["can_arena_num"], info["arena_cdtime"] = arena.can_challenge_num_and_cdtime(world, uid)
    # EnPractice::getPracticeLastSec: -1 while idle training is locked; 0 = not training.
    info["practice_last_time"] = practice.last_seconds(world, uid)
    info["login_time"] = session.values.get("global.login_time", 0)
    charge = db.conn.execute("SELECT SUM(gold_num) FROM t_bbpay_gold WHERE uid = ?", (uid,)).fetchone()[0]
    info["charge_gold"] = int(charge or 0)
    info["login_type"] = "default"

    stored: dict[str, Any] = info["va_user"] if isinstance(info["va_user"], dict) else {}
    info["opclient_reward"] = stored.get("opclient_reward", 0)
    _init_va_user(stored, int(time.time()))
    goodwill = dict(stored["goodwill"])
    goodwill["heritage"] = {**goodwill.get("heritage", {}), "cfg_gold_num": NUM_HERIAGE_GOODWILL}
    va_user: dict[str, Any] = {"goodwill": goodwill, "group_info": stored["group_info"]}

    souls = soul.get(world, uid)
    info["blueSoul"], info["purpleSoul"], info["greenSoul"] = souls["blue"], souls["purple"], souls["green"]
    if info["show_dress"]:
        room = dress.get_room_info(world, uid)
        va_user["dress"] = [_master_dress_template(world, master_hid)]
        va_user["imageDress"] = [{"template_id": room["cur_dress"]}]
    ride_info = ride.get_info(world, uid)
    va_user["rideid"] = ride_info["cur_ride"]
    va_user["showride"] = ride_info["is_show"]
    info["va_user"] = va_user
    info["show_vip"] = 1
    info["elvesinfo"] = []
    # TreasureLogic::fixTreasure runs at login (treasure.on_login); the merged-server login counter has nothing to
    # count on a server never merged.
    return info


@rpc("user.getSettings")
def get_settings(session: Session) -> dict[str, Any]:
    """``User::getSettings``"""
    assert session.uid is not None
    fields = get_fields(session.world, session.uid, ["mute", "visible_type"])
    return {"mute": fields["mute"], "visible_type": fields["visible_type"]}


@rpc("user.setVisibleCount")
def set_visible_count(session: Session, visible_type: Any) -> str:
    """``User::setVisibleCount``: how many other characters the town shows (from the next town entered)."""
    assert session.uid is not None
    visible_type = int(visible_type)
    if not 0 <= visible_type < len(VISIBLE_COUNT):
        raise RpcError("fake", f"invalid visible type {visible_type}")
    session.world.database.update(TABLE, {"visible_type": visible_type}, [("uid", "=", session.uid)])
    session.values["global.visibleCount"] = VISIBLE_COUNT[visible_type]
    return "ok"


# -- execution (stamina), free tokens and the blood package -------------------------------------------------------
#: ``UserConf``
SECOND_PER_EXECUTION = 120
MAX_EXECUTION = 1_800_000_000
#: ``ExtraExecutionConf``: when the free tokens come back each day, and how many of each.
EXECUTION_RESET_TIMES = ("12:00:00", "19:30:00")
EXECUTION_CFG = {"vassal_execution": 1, "copy_execution": 1, "resource_execution": 1, "attack_execution": 1}
#: ``UserConf::BLOOD_PACKAGE_LEVEL``
BLOOD_PACKAGE_LEVEL = 0


def calc_execution(exe_time: int, cur: int, now: int | None = None) -> tuple[int, int]:
    """``UserLogic::calcExecution``: one point every 120 s since ``exe_time`` (not past the maximum)."""
    now = int(time.time()) if now is None else now
    gained = (now - exe_time) // SECOND_PER_EXECUTION
    if gained > 0:
        exe_time += SECOND_PER_EXECUTION * gained
        if cur < MAX_EXECUTION:
            cur = min(cur + gained, MAX_EXECUTION)
    return exe_time, cur


def current_execution(world: World, uid: int) -> int:
    """``getCurExecution``: regenerates (and stores) the execution."""
    row = get_fields(world, uid, ["execution_time", "cur_execution"])
    exe_time, cur = calc_execution(int(row["execution_time"]), int(row["cur_execution"]))
    world.database.update(TABLE, {"execution_time": exe_time, "cur_execution": cur}, [("uid", "=", uid)])
    return cur


def add_execution(world: World, uid: int, num: int) -> bool:
    """``addExecution`` / ``subExecution``: regenerate, then add (no maximum); below 0 gives 0 and False."""
    cur = current_execution(world, uid) + int(num)
    world.database.update(TABLE, {"cur_execution": max(cur, 0)}, [("uid", "=", uid)])
    return cur >= 0


def sub_extra_execution(world: World, uid: int, column: str, num: int) -> bool:
    """``subExtraExecution`` (``subCopyExecution`` & co.): nothing changes when there are not enough."""
    cur = int(get_fields(world, uid, [column])[column])
    if cur < num:
        return False
    world.database.update(TABLE, {column: cur - num}, [("uid", "=", uid)])
    return True


def max_blood_package(world: World, uid: int) -> int:
    """``getMaxBloodPackage``: grows with the ship's medical room level and the main character's level."""
    from . import sailboat

    medical_room_level = sailboat.cabin_level(world, uid, sailboat.MEDICAL_ROOM)
    value = ((medical_room_level + 1) * int(world.table("MEDICAL_ROOM")["max_hp_package_percent"])
             + (master_level(world, uid) + 4) * BLOOD_PACKAGE_LEVEL)
    return int(-(-value // 1))


def add_blood_package(world: World, uid: int, num: int) -> bool:
    """``UserObj::addBloodPackage``: over the maximum is refused; an empty package being refilled heals every
    recruited hero (``addHpToMaxForRecruit``)."""
    cur = int(get_fields(world, uid, ["blood_package"])["blood_package"])
    if max_blood_package(world, uid) < num + cur:
        raise RpcError("fake", "blood package over its maximum")
    heal = cur == 0 and num > 0
    world.database.update(TABLE, {"blood_package": max(cur + num, 0)}, [("uid", "=", uid)])
    if cur + num < 0:
        return False
    if heal:
        for row in hero.recruited(world, uid).values():
            hero.set_to_max_hp(world, row)
    return True


def full_blood_package(world: World, uid: int) -> None:
    """``UserObj::fullBloodPackage``: the package filled to its (new) maximum."""
    diff = max_blood_package(world, uid) - int(get_fields(world, uid, ["blood_package"])["blood_package"])
    if diff > 0:
        add_blood_package(world, uid, diff)


def sub_fit_blood_package(world: World, uid: int, num: int) -> int:
    """``subFitBloodPackage``: takes up to ``num``; returns what was taken."""
    cur = int(get_fields(world, uid, ["blood_package"])["blood_package"])
    taken = min(int(num), cur)
    world.database.update(TABLE, {"blood_package": cur - taken}, [("uid", "=", uid)])
    return taken


def _last_reset_time(now: int) -> int:
    """``getNeedUpdateExtraExecutionTime``: the latest reset time that has passed (yesterday's last one before
    today's first)."""
    day = time.localtime(now)

    def at(clock: str, days: int = 0) -> int:
        h, m, s = (int(x) for x in clock.split(":"))
        return int(time.mktime((day.tm_year, day.tm_mon, day.tm_mday + days, h, m, s, 0, 0, -1)))

    times = sorted(EXECUTION_RESET_TIMES)
    if now < at(times[0]):
        return at(times[-1], -1)
    return max(at(t) for t in times if at(t) <= now)


def extra_execution(world: World, uid: int, now: int | None = None) -> None:
    """``UserObj::extraExecution``: after each reset time, the free tokens come back and the blood package is
    filled."""
    now = int(time.time()) if now is None else now
    last = _last_reset_time(now)
    if int(get_fields(world, uid, ["copy_execution_time"])["copy_execution_time"]) >= last:
        return
    diff = max_blood_package(world, uid) - int(get_fields(world, uid, ["blood_package"])["blood_package"])
    if diff:
        add_blood_package(world, uid, diff)  # fullBloodPackage
    fields: dict[str, int] = {}
    for column, num in EXECUTION_CFG.items():
        fields[column] = num
        fields[f"{column}_time"] = last
    world.database.update(TABLE, fields, [("uid", "=", uid)])


def add_fight_cd_time(world: World, uid: int, seconds: int) -> bool:
    """``addFightCDTime``: only when the cooldown has run out.

    🧪 Invented (the user's request): VIP characters (``vip`` > 0) get no cooldown between battles."""
    now = int(time.time())
    fields = get_fields(world, uid, ["fight_cdtime", "vip"])
    if int(fields["vip"]) > 0:
        return True
    if int(fields["fight_cdtime"]) > now:
        return False
    world.database.update(TABLE, {"fight_cdtime": now + int(seconds)}, [("uid", "=", uid)])
    return True


#: ``UserConf::CAN_RECRUIT_NUM``
CAN_RECRUIT_NUM = 1000


def _va_user(world: World, uid: int) -> dict[str, Any]:
    va = get_fields(world, uid, ["va_user"])["va_user"]
    return va if isinstance(va, dict) else {}


@rpc("user.getArrConfig")
def get_arr_config(session: Session) -> Any:
    """The client's saved settings lists (``va_user.arr_config``)."""
    assert session.uid is not None
    return _va_user(session.world, session.uid).get("arr_config") or []


@rpc("user.getVaConfig")
def get_va_config(session: Session) -> Any:
    """The client's saved settings (``va_user.va_config``)."""
    assert session.uid is not None
    return _va_user(session.world, session.uid).get("va_config") or []


#: ``UserConf::VA_CONFIG_SIZE`` / ``ARR_CONFIG_SIZE``; the longest string kept
VA_CONFIG_SIZE, ARR_CONFIG_SIZE, CONFIG_STRING_LEN = 10, 50, 100


def _plain(value: Any) -> bool:
    return not isinstance(value, (dict, list)) and not (isinstance(value, str) and len(value) > CONFIG_STRING_LEN)


@rpc("user.setVaConfig")
def set_va_config(session: Session, va_config: Any) -> str:
    """Save the client's settings: up to 10 plain values."""
    assert session.uid is not None
    values = list(va_config.values()) if isinstance(va_config, dict) else list(va_config or [])
    if len(values) > VA_CONFIG_SIZE or not all(_plain(v) for v in values):
        raise RpcError("fake", "bad settings")
    va = _va_user(session.world, session.uid)
    va["va_config"] = va_config
    session.world.database.update(TABLE, {"va_user": va}, [("uid", "=", session.uid)])
    return "ok"


@rpc("user.setArrConfig")
def set_arr_config(session: Session, key: Any, value: Any) -> str:
    """Save one named settings value (a plain value or a list of up to 50); at most 50 names. rpcfw's length check
    of a single string read an unset variable, so it never applied; strings over 100 characters are refused here."""
    assert session.uid is not None
    items = list(value.values()) if isinstance(value, dict) else value if isinstance(value, list) else [value]
    if len(items) > ARR_CONFIG_SIZE or not all(_plain(v) for v in items):
        raise RpcError("fake", "bad settings")
    va = _va_user(session.world, session.uid)
    arr = dict(va.get("arr_config") or {})
    arr[key] = value
    if len(arr) > ARR_CONFIG_SIZE:
        raise RpcError("fake", "too many settings")
    va["arr_config"] = arr
    session.world.database.update(TABLE, {"va_user": va}, [("uid", "=", session.uid)])
    return "ok"


@rpc("user.getCanRecruitHeroNum")
def get_can_recruit_hero_num(session: Session) -> int:
    """How many heroes may be recruited: 1000, plus the extra positions bought (``ext_hero_pos``, from 0)."""
    assert session.uid is not None
    va = _va_user(session.world, session.uid)
    return CAN_RECRUIT_NUM + (int(va["ext_hero_pos"]) + 1 if "ext_hero_pos" in va else 0)


@rpc("user.setMute")
def set_mute(session: Session, is_mute: Any) -> str:
    assert session.uid is not None
    if is_mute not in (0, 1):
        raise RpcError("fake", f"bad mute {is_mute!r}")
    session.world.database.update(TABLE, {"mute": int(is_mute)}, [("uid", "=", session.uid)])
    return "ok"
