"""Campaign auto-battle (``rpcfw/module/copy/AutoAtk.class.php``): repeat a beaten army without fighting.

``startAutoAtk`` sets an army (``AUTO_ATK``) to be beaten up to 500 times; one win counts every 2 minutes
(``AUTO_ATTACK_TIME``), each taking the army's stamina and giving its belly, experience points and hero experience
(to every hero in the formation, with the guild and festival bonuses) and its drops (to the temporary bag). The
client asks for the wins due (``attackOnce``); 5 gold wins one at once (``attackOnceByGold``) or the rest
(``endAttackByGold``). Wins due while away are counted at login and given by ``checkWhenLogin``.
"""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..rpc.registry import registry
from ..world import World
from . import bag, hero, item, switch, task, user

TABLE = "t_auto_atk"
FIELDS = ["uid", "copy_id", "army_id", "start_time", "times", "annihilate", "last_atk_time", "va_auto_atk_info"]
#: ``CopyConf``
AUTO_ATTACK_TIME = 120
AUTO_ATTACK_COIN = 5
MAX_AUTO_ATK_TIMES = 500
LITTLE_WHITE_PERCENT = 10000
#: ``SwitchDef::ATTACK_CONTINOUS``; ``TaskOperateType::AUTO_ATK``
SWITCH_ATTACK_CONTINOUS = 15
OPERATE_AUTO_ATK = 38
LOGIN_RESULT = "tmp.auto_atk"
#: ``Hero::modifyHeroByOther``'s message: a hero's level, experience and hp, set as given by the client
PUSH_HERO_PROPERTY = "sc.hero.updateProperty"
#: 🧪 seconds of the client's 2-minute timer running ahead of the server's clock
TIMER_SLACK = 5
#: ``AutoAtkConf`` (``conf/AutoAtkHook.cfg.php``): what cannot be done while auto-battling
BLOCKED_MODULES = frozenset({"map", "elitecopy", "worldResource"})
BLOCKED_METHODS = frozenset({
    "copy.getUserLatestCopyInfo", "copy.getCopiesInfoByCopyChooseID", "copy.isEnemyDefeated",
    "copy.getEnemiesDefeatNum", "copy.attack", "copy.getGroupArmyDefeatNum", "copy.getPrize", "copy.createTeam",
    "copy.joinTeam", "copy.clearFightCdByGold", "copy.getReplayList", "copy.enterCopy", "copy.leaveCopy",
    "guild.enterClub", "guild.leaveClub", "boss.attack", "boss.enterBossCopy", "boss.inspire", "boss.inspireByGold",
    "boss.leaveBossCopy", "boss.revive", "boss.subCdTime", "boss.over", "port.attackResource", "port.enterPort",
    "port.enterPortResource", "port.excavateResource", "port.extendResourceTimeByGold", "port.givenupResource",
    "port.leavePort", "port.leavePortResource", "port.moveInPort", "port.plunderResource", "port.portBerthInfo",
    "port.resetPlunderCdByGold", "port.resourceInfo", "port.selfBerthInfo"})


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _empty_gains() -> dict[str, Any]:
    return {"belly": 0, "exp": 0, "experience": 0, "items": []}


def load(world: World, uid: int) -> dict[str, Any] | None:
    """``MyAutoAtk``: the character's auto-battle (None before the first)."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        if not switch.is_open(world, uid, SWITCH_ATTACK_CONTINOUS):
            raise RpcError("fake", "auto-battle is not open")
        return None
    for key in FIELDS[:-1]:
        row[key] = int(row[key])
    gains = dict(row["va_auto_atk_info"] or _empty_gains())
    items = gains.get("items") or []
    gains["items"] = list(items.values()) if isinstance(items, dict) else list(items)
    row["va_auto_atk_info"] = gains
    return row


def _save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: row[k] for k in FIELDS[1:]}, [("uid", "=", row["uid"])])


def _stop(row: dict[str, Any]) -> dict[str, Any]:
    """``stopAutoAtking``: answers what was gathered."""
    gathered: dict[str, Any] = row["va_auto_atk_info"]
    row.update(copy_id=0, army_id=0, start_time=0, times=0, annihilate=0, last_atk_time=0,
               va_auto_atk_info=_empty_gains())
    return gathered


def _formation_heroes(world: World, uid: int) -> list[dict[str, Any]]:
    fid = int(user.get_fields(world, uid, ["cur_formation"])["cur_formation"])
    row = world.database.select_one("t_hero_formation", None, [("uid", "=", uid), ("fid", "=", fid)])
    hids = [int(row[k] or 0) for k in hero.FORMATION_KEYS] if row else []
    return [r for r in (hero.get_row(world, h) for h in hids if h) if r is not None]


def _drops(world: World, uid: int, army: Any, times: int) -> dict[str, Any]:
    """``dropItems``: the army's drops, ``times`` over, into the temporary bag (the rest is lost once it is full)."""
    drop_ids = [int(d) for d in (army["drop_id"] or {}).values()]
    if not drop_ids or not drop_ids[0] or times == 0:
        return {"item": [], "bag": []}
    the_bag = bag.Bag(world, uid)
    won: list[dict[str, Any]] = []
    full = False
    for drop_id in drop_ids:
        for _ in range(times):
            for item_id in bag.drop_items(world, drop_id, uid):
                row = item.get(world, item_id)
                if not full and row is not None and the_bag.add_item(item_id, True):
                    won.append(item.info(world, row))
                else:
                    full = True
                    item.delete(world, item_id)
    return {"item": won, "bag": the_bag.update()}


def _execute(world: World, uid: int, row: dict[str, Any], times: int, gold: int = 0,
             login: bool = False) -> dict[str, Any]:
    """``attackExecute``: count up to ``times`` wins."""
    from .copy import FESTIVAL_COPY, _festival_override, _guild_buffer

    army = world.table("AUTO_ATK")[row["army_id"]]
    exp_add, experience_add = _guild_buffer(world, uid)
    exp = int(int(army["exp"]) * (1 + exp_add / LITTLE_WHITE_PERCENT))
    experience = int(int(army["experience"]) * (1 + experience_add / LITTLE_WHITE_PERCENT)
                     * _festival_override(world, FESTIVAL_COPY))
    stamina, belly = int(army["execution"]), int(army["belly"])
    done, last, gathered = 0, 0, None
    while done < times:
        if login:  # preSubExecution: before the login's regeneration
            cur = int(user.get_fields(world, uid, ["cur_execution"])["cur_execution"])
            if cur < stamina:
                break
            world.database.update(user.TABLE, {"cur_execution": cur - stamina}, [("uid", "=", uid)])
        elif user.current_execution(world, uid) < stamina:
            break
        else:
            user.add_execution(world, uid, -stamina)
        done += 1
        user.add_resource(world, uid, "belly_num", belly)
        master_level = user.master_level(world, uid)
        for hero_row in [hero.master_row(world, uid)] + [h for h in _formation_heroes(world, uid)
                                                          if not hero.is_master_hero(int(h["htid"]))]:
            hero.add_exp(world, hero_row, exp, master_level)
            master_level = user.master_level(world, uid)
        user.add_resource(world, uid, "experience_num", experience)
        if gold and not user.add_resource(world, uid, "gold_num", -gold):
            raise RpcError("fake", "not enough gold")
        task.notify_operate(world, uid, OPERATE_AUTO_ATK)
        last = int(time.time())
        row["annihilate"] += 1
        row["last_atk_time"] = last
        gains = row["va_auto_atk_info"]
        gains["belly"] += belly
        gains["exp"] += exp
        gains["experience"] += experience
        if row["annihilate"] >= row["times"]:
            gathered = _stop(row)
            break
    items = _drops(world, uid, army, done)
    from . import achievements

    achievements.notify(world, uid, achievements.AUTO_ATK_TIMES, done)
    from . import festival

    for _ in range(done):
        festival.add_point(world, uid, festival.AUTO_ATK)
    if gathered is None:
        row["va_auto_atk_info"]["items"].append(items["item"])
        gathered = row["va_auto_atk_info"]
    else:
        gathered["items"].append(items["item"])
    master = hero.master_row(world, uid)
    return {"items": items, "last_atk_time": last, "add_exp": exp, "experience": experience,
            "exp": int(master["exp"]), "lv": int(master["level"]), "once_times": done, "va_auto_atk_info": gathered}


@registry.before_request
def _filter(session: Session, method: str) -> None:
    """rpcfw's ``AutoAttackFilter`` hook: while auto-battling the campaign, map, boss and port calls are refused
    (``dummy``)."""
    if session.uid is None or (method.split(".")[0] not in BLOCKED_MODULES and method not in BLOCKED_METHODS):
        return
    if switch.is_open(session.world, session.uid, SWITCH_ATTACK_CONTINOUS) and _running(session.world, session.uid):
        raise RpcError("dummy", f"{method} while auto-battling")


def _running(world: World, uid: int) -> dict[str, Any] | None:
    row = load(world, uid)
    if row is None or row["start_time"] == 0:
        return None
    return row


def _nothing_done(world: World, uid: int) -> dict[str, Any]:
    """🧪 The answer when the client still shows a run the server has ended (its last wins came in one answer, or
    its timer ran apart): rpcfw refused, which left the client's auto-battle window stuck. No wins, so the client
    moves to its end screen."""
    master = hero.master_row(world, uid)
    return {"items": {"item": [], "bag": {}}, "last_atk_time": 0, "add_exp": 0, "experience": 0,
            "exp": int(master["exp"]), "lv": int(master["level"]), "once_times": 0, "va_auto_atk_info": _empty_gains()}


def _finished(world: World, row: dict[str, Any]) -> dict[str, Any] | None:
    if row["annihilate"] >= row["times"]:
        gathered = _stop(row)
        _save(world, row)
        return {"va_auto_atk_info": gathered}
    return None


def _due(row: dict[str, Any]) -> int:
    left = int(row["times"]) - int(row["annihilate"])
    return min(left, (int(time.time()) - int(row["last_atk_time"]) + TIMER_SLACK) // AUTO_ATTACK_TIME)


def attack_due(world: World, uid: int, login: bool = False) -> Any:
    """``AutoAtk::attackOnce``"""
    row = load(world, uid)
    if row is None or row["start_time"] == 0:
        return "ok" if login else _nothing_done(world, uid)
    done = _finished(world, row)
    if done is not None:
        return done
    times = _due(row)
    if times <= 0:
        return "err"
    result = _execute(world, uid, row, times, login=login)
    _save(world, row)
    return result


def on_login(session: Session) -> None:
    """``User::userLogin``: wins due while away are counted before stamina regenerates; ``checkWhenLogin``
    gives the result."""
    world, uid = session.world, _uid(session)
    if not switch.is_open(world, uid, SWITCH_ATTACK_CONTINOUS):
        return
    before = load(world, uid)
    result = attack_due(world, uid, login=True)
    if result == "err" and before is not None:
        result = {**before, "items": [], "once_times": 0}
    elif result != "ok" and before is not None:
        result.update(copy_id=before["copy_id"], army_id=before["army_id"], start_time=before["start_time"],
                      times=before["times"], annihilate=before["annihilate"] + int(result.get("once_times", 0)))
    session.values[LOGIN_RESULT] = result


def _sync_heroes(session: Session, result: Any) -> Any:
    """🧪 After wins, ``sc.hero.updateProperty`` with the fighting heroes' level, experience and hp. The client's
    auto-battle window adds ``once_times × add_exp`` to the heroes' experience but never raises their level
    (``CopyOnHookProxy.addExpToHero``), so its experience bar stayed full and the level behind until the next login.
    Sent after the answer (``flush_pushes``), so it replaces the client's own sum."""
    if isinstance(result, dict) and int(result.get("once_times") or 0) > 0:
        world, uid = session.world, _uid(session)
        heroes = [hero.master_row(world, uid)] + [h for h in _formation_heroes(world, uid)
                                                  if not hero.is_master_hero(int(h["htid"]))]
        session.values.setdefault("push.pending", []).append((PUSH_HERO_PROPERTY, [
            {"hid": int(h["hid"]), "exp": int(h["exp"]), "level": int(h["level"]), "curHp": int(h["curHp"])}
            for h in heroes]))
    return result


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("copy.startAutoAtk")
def start_auto_atk(session: Session, copy_id: Any, enemy_id: Any, times: Any) -> str:
    world, uid = session.world, _uid(session)
    copy_id, enemy_id, times = int(copy_id), int(enemy_id), int(times)
    if copy_id <= 0 or times > MAX_AUTO_ATK_TIMES or times <= 0:
        raise RpcError("fake", "bad auto-battle")
    if not switch.is_open(world, uid, SWITCH_ATTACK_CONTINOUS):
        raise RpcError("fake", "auto-battle is not open")
    from .copy import Copies

    copy = Copies(world, uid).get(copy_id)
    army = world.table("AUTO_ATK").get(enemy_id)
    if (army is None or copy is None or enemy_id not in copy["va_copy_info"]["defeat_id_times"]
            or user.current_execution(world, uid) < int(army["execution"]) * times):
        raise RpcError("fake", "this army cannot be auto-battled")
    now = int(time.time())
    row = {"uid": uid, "copy_id": copy_id, "army_id": enemy_id, "start_time": now, "times": times, "annihilate": 0,
           "last_atk_time": now, "va_auto_atk_info": _empty_gains(), "status": 1}
    if world.database.select_one(TABLE, ["uid"], [("uid", "=", uid)]) is None:
        world.database.insert(TABLE, row)
    else:
        _save(world, row)
    return "ok"


@rpc("copy.getAutoAtkInfo")
def get_auto_atk_info(session: Session) -> Any:
    row = load(session.world, _uid(session))
    return row if row is not None else False


@rpc("copy.attackOnce")
def attack_once(session: Session, is_login: Any = False) -> Any:
    return _sync_heroes(session, attack_due(session.world, _uid(session), bool(is_login)))


@rpc("copy.cancelAutoAtk")
def cancel_auto_atk(session: Session) -> Any:
    """Stop, counting the wins due first."""
    world, uid = session.world, _uid(session)
    row = _running(world, uid)
    if row is None:
        return {"va_auto_atk_info": _empty_gains()}
    done = _finished(world, row)
    if done is not None:
        return done
    times = _due(row)
    if times <= 0:
        gathered = _stop(row)
        _save(world, row)
        return {"va_auto_atk_info": gathered}
    result = _execute(world, uid, row, times)
    gathered = _stop(row)
    result.setdefault("va_auto_atk_info", gathered)
    _save(world, row)
    return _sync_heroes(session, result)


@rpc("copy.attackOnceByGold")
def attack_once_by_gold(session: Session) -> Any:
    world, uid = session.world, _uid(session)
    row = _running(world, uid)
    if row is None:
        return _nothing_done(world, uid)
    done = _finished(world, row)
    if done is not None:
        return done
    if int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) < AUTO_ATTACK_COIN:
        raise RpcError("fake", "not enough gold")
    result = _execute(world, uid, row, 1, AUTO_ATTACK_COIN)
    _save(world, row)
    return _sync_heroes(session, result)


@rpc("copy.endAttackByGold")
def end_attack_by_gold(session: Session) -> Any:
    world, uid = session.world, _uid(session)
    row = _running(world, uid)
    if row is None:
        return _nothing_done(world, uid)
    done = _finished(world, row)
    if done is not None:
        return done
    left = row["times"] - row["annihilate"]
    if int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) < AUTO_ATTACK_COIN * left:
        raise RpcError("fake", "not enough gold")
    result = _execute(world, uid, row, left, AUTO_ATTACK_COIN)
    _save(world, row)
    return _sync_heroes(session, result)


@rpc("copy.checkWhenLogin")
def check_when_login(session: Session) -> Any:
    return session.values.pop(LOGIN_RESULT, None) or "ok"
