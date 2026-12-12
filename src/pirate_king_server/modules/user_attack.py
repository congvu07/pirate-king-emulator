"""Attacking a player of another camp in the same town's harbours (``rpcfw/module/user/UserAttack``; ``user.attack``).

One execution (attack execution first) and a 10 s fight wait. Both sides keep their hp. The attacker gains prestige:
``min(level₂ - 10, 10 + atk_value₂ / 5 + level₂ - level₁)``, halved on a defeat. A win clears the attacker's own
protection, adds 1 to its attack value (``atk_value``), takes 1 from the defender's, and protects the defender for
``1800 s × (1 - modulus)``, the modulus growing with the defender's attack value. Mails 301-304 carry the replay.
``error_code``: 10000 done, 10001 defender protected, 10002 fight wait, 10003 own formation unfit, 10004 the
defender has no harbour fights yet, 10100 refused (switch, execution, same camp, other town).
"""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from . import achievements, active, battle, daytask, mail, port, switch, task, user

#: ``SwitchDef::PORT_ATTACK``
SWITCH_PORT_ATTACK = 29
#: ``BattleType::HARBOR``
BATTLE_HARBOR = 4
#: ``UserAttackConfig``
PROTECT_TIME_BASIC = 1800
PROTECT_TIME_MODULUS = {0: 0, 5: 500, 20: 1000, 40: 2000, 50: 4000, 80: 6000, 100: 8000, 150: 9000}
MODULUS = 10000
PRESTIGE_BASIC, PRESTIGE_ATTACK_DIVIDE = 10, 5
ATTACK_VALUE_COLOR_PURPLEP_MIN = 251
PRESTIGE_SUCCESS_MODULUS = {False: 5000, True: 0}
ATTACK_EXECUTION, ATTACK_FIGHT_CDTIME = 1, 10
BATTLE_BG_ID, MUSIC_ID = 27, 17
#: ``MailTemplateID``: attacker's / defender's by success
MAIL_ATTACK = {True: 303, False: 304}
MAIL_DEFEND = {False: 301, True: 302}
#: ``TaskOperateType::PORT_ATTACK``
OPERATE_PORT_ATTACK = 21


class _Refused(Exception):
    """An early ``return`` of rpcfw (whose changes were never saved): roll back and answer ``code``."""

    def __init__(self, code: int, **extra: Any) -> None:
        super().__init__(code)
        self.answer = {"error_code": code, **extra}


def _prestige(level: int, other_level: int, other_atk_value: int, won: bool) -> int:
    """``attackCallback``"""
    base = min(other_level - PRESTIGE_BASIC,
               PRESTIGE_BASIC + other_atk_value // PRESTIGE_ATTACK_DIVIDE + other_level - level)
    return max(0, int(base * (1 - PRESTIGE_SUCCESS_MODULUS[won] / MODULUS)))


def _add_protect(cd_time: int, base: int, add: int, now: int) -> dict[str, int]:
    """``addProtectCDTime(..., false)`` / ``addCDTime``: each protection of the day lasts longer by the sum of the
    day's earlier ones (``protect_cdtime_base``, reset when the new end falls on another day)."""
    if not is_same_day(cd_time):
        base = 0
    base += add
    cd_time = max(cd_time, now) + base
    if not is_same_day(cd_time):
        base = 0
    return {"protect_cdtime": cd_time, "protect_cdtime_base": base}


@rpc("user.attack")
def attack(session: Session, des_uid: Any) -> dict[str, Any]:
    """``User::attack``"""
    world = session.world
    assert session.uid is not None
    uid, other = session.uid, int(des_uid)
    if other == 0:
        raise RpcError("fake", "uid 0")
    try:
        with world.database.transaction():
            return _attack(session, uid, other)
    except _Refused as refused:
        return refused.answer


def _attack(session: Session, uid: int, other: int) -> dict[str, Any]:
    from .copy import _sub_hero_hp
    from .port import _fighters, _side

    world = session.world
    if not switch.is_open(world, uid, SWITCH_PORT_ATTACK):
        raise _Refused(10100)
    if not switch.is_open(world, other, SWITCH_PORT_ATTACK):
        raise _Refused(10004)
    theirs = user.get_fields(world, other, ["protect_cdtime", "atk_value", "group_id"])
    if int(theirs["protect_cdtime"]) > time.time():
        raise _Refused(10001, protect_cdtime=int(theirs["protect_cdtime"]))
    extra = int(user.get_fields(world, uid, ["attack_execution"])["attack_execution"])
    if extra >= ATTACK_EXECUTION:
        user.sub_extra_execution(world, uid, "attack_execution", ATTACK_EXECUTION)
    else:
        user.sub_extra_execution(world, uid, "attack_execution", extra)
        if not user.add_execution(world, uid, -(ATTACK_EXECUTION - extra)):
            raise _Refused(10100)
    if not user.add_fight_cd_time(world, uid, ATTACK_FIGHT_CDTIME):
        raise _Refused(10002)
    if int(user.get_fields(world, uid, ["group_id"])["group_id"]) == int(theirs["group_id"]):
        raise _Refused(10100)
    mine, their_port = port.port_of(world, uid), port.port_of(world, other)
    if not mine or not their_port or port.town_of_port(world, mine) != port.town_of_port(world, their_port):
        raise _Refused(10100)
    fighters, ok = _fighters(world, uid)
    if not ok:
        raise _Refused(10003)
    defenders, _ok = _fighters(world, other)
    level, other_level = user.master_level(world, uid), user.master_level(world, other)
    gained = {"prestige": 0}

    def callback(server: dict[str, Any]) -> dict[str, int]:
        won = battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]
        gained["prestige"] = _prestige(level, other_level, int(theirs["atk_value"]), won)
        user.add_resource(world, uid, "prestige_num", gained["prestige"])
        return {"prestige": gained["prestige"]}

    result = battle.do_hero(world, _side(world, uid, fighters), _side(world, other, defenders), 0, callback,
                            extra={"bgid": BATTLE_BG_ID, "musicId": MUSIC_ID, "type": BATTLE_HARBOR})
    server = result["server"]
    cur_hp = _sub_hero_hp(world, server["team1"])
    _sub_hero_hp(world, server["team2"])
    won = battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]
    achievements.notify(world, uid, achievements.ATK_OTHERS_TIMES, 1)
    achievements.notify(world, other, achievements.RS_ATKED_TIMES, 1)
    if int(theirs["atk_value"]) >= ATTACK_VALUE_COLOR_PURPLEP_MIN:
        achievements.notify(world, uid, achievements.ATK_RS_TIMES, 1)
    if won:
        db, now = world.database, int(time.time())
        mine_now = user.get_fields(world, uid, ["atk_value"])
        db.update(user.TABLE, {"protect_cdtime": now, "atk_value": int(mine_now["atk_value"]) + 1},
                  [("uid", "=", uid)])
        modulus = 0
        for threshold in sorted(PROTECT_TIME_MODULUS):
            if threshold > int(theirs["atk_value"]):
                break
            modulus = PROTECT_TIME_MODULUS[threshold]
        protect = int((1 - modulus / MODULUS) * PROTECT_TIME_BASIC)
        current = user.get_fields(world, other, ["protect_cdtime", "protect_cdtime_base", "atk_value"])
        db.update(user.TABLE, {**_add_protect(int(current["protect_cdtime"]), int(current["protect_cdtime_base"]),
                                              protect, now),
                               "atk_value": max(0, int(current["atk_value"]) - 1)}, [("uid", "=", other)])
    brid = int(server["brid"])
    for receiver, template_id, about in ((uid, MAIL_ATTACK[won], other), (other, MAIL_DEFEND[not won], uid)):
        mail._send(world, mail.BATTLE_MAIL, mail.SYSTEM_UID, receiver, template_id, "", "",
                   {"data": [mail.template_user(world, about), gained["prestige"]], "replay": brid})
    daytask.notify(world, uid, daytask.PORT_ATTACK)
    task.notify_operate(world, uid, OPERATE_PORT_ATTACK)
    active.add_times(world, uid, active.PORT_ATK)
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_PORT_ATK)
    fields = user.get_fields(world, uid, ["blood_package", "prestige_num", "atk_value", "protect_cdtime",
                                          "fight_cdtime"])
    return {"error_code": 10000, "fight_ret": result["client"], "blood_package": int(fields["blood_package"]),
            "prestige": int(fields["prestige_num"]), "atk_value": int(fields["atk_value"]),
            "protect_cdtime": int(fields["protect_cdtime"]), "fight_cdtime": int(fields["fight_cdtime"]),
            "cur_hp": cur_hp, "appraisal": server["appraisal"]}
