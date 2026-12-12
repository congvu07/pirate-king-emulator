"""Quests (``rpcfw/module/task``).

A quest is a key of btstore ``TASKS``. Each acceptance is a ``t_task`` row (``kid`` from the ``kid`` id generator)
whose ``status`` goes ACCEPT -> COMPLETE (or DELETE when abandoned or reset); ``va_task`` holds the progress as a list
of ``{type, key, value}``. From those rows and the quest table every quest falls in one of five groups:

* ``accept``: taken and not yet handed in (``status`` ACCEPT, or CAN_SUBMIT once the goal is reached);
* ``canAccept``: the accept conditions (level, previous quest...) hold;
* ``unaccept``: they do not (yet);
* ``complete`` / ``mainComplete``: done as many times as the quest allows (main-story quests in the latter).

rpcfw kept the groups in the session; here they are rebuilt from the database for every request, which gives the
same answers. Other modules report what the player did (``notify_*``: an operation, a beaten army, a level-up...);
at the end of the request (``TaskUpdate`` hook) the quests are re-checked and changes go to the client as a
``task.updateTask`` push.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any

from ..rpc import RpcError, Session, registry, rpc
from ..util import DAY_OFFSET, game_date
from ..world import World

TABLE = "t_task"
#: ``TaskConf::MAX_ACCEPTED_NUM``
MAX_ACCEPTED_NUM = 2000
#: ``UserConf::INIT_TASK_ID`` / ``INIT_CLOTHING_TID``: the quest and the clothes a new character starts with.
INIT_TASK_ID = 15
INIT_CLOTHING_TID = 14001
PUSH_METHOD = "task.updateTask"


class Status:
    """``TaskStatus``"""

    UNSUPPORTED = -1
    DELETE = 0
    CAN_SUBMIT = 1
    CAN_ACCEPT = 2
    ACCEPT = 3
    COMPLETE = 4


class MainType:
    DAY = 1
    WEEK = 2
    MONTH = 3
    MAIN = 4
    NORMAL = 5
    ACTIVITY = 6


class AcceptType:
    LEVEL = 1
    GENDER = 2
    PRESTIGE = 3
    SUCCESS = 4
    BEAT_ARMY = 5
    COPY = 6
    PERIOD = 7
    PRE_TASK_ID = 8
    IS_REWARD = 9


class CompleteType:
    BEAT_ARMY = 1
    BEAT_ARMY_ITEM = 2
    ITEM = 3
    FIND_NPC = 4
    BEAT_ARMY_LEVEL = 5
    OPERATE = 6
    BUILDING_UPGRADE = 7
    USER_PROPERTY = 8
    HERO_UPGRADE = 11
    LOGIN = 12


class DataType:
    ARMY = 1
    ITEM = 2
    BEAT_ARMY_LEVEL = 3
    OPERATE = 4
    BUILDING_UPGRADE = 5
    USER_PROPERTY = 6
    HERO_UPGRADE = 7
    LOGIN = 8


class RewardType:
    BELLY = 1
    EXPERIENCE = 2
    PRESTIGE = 3
    EXP = 4
    FOOD = 5
    TITLE = 6
    DROPTABLE_ID = 7
    TASK_ID = 8
    HERO = 9


#: ``TaskCountReward::REWARD_LEVEL``: rewards are multiplied by the level.
REWARD_LEVEL = 2

# ``TaskOperateType``, the operations other modules report.
OPERATE_ARMING = 1
OPERATE_REINFORCE = 2
OPERATE_RECRUIT = 3
OPERATE_FORMATION = 4
OPERATE_FORMATION_LV = 39
OPERATE_JOIN_OR_CREATE_GUILD = 15

#: ``BattleDef::$APPRAISAL``: battle grades, best first.
APPRAISAL = {"SSS": 1, "SS": 2, "S": 3, "A": 4, "B": 5, "C": 6, "D": 7, "E": 8, "F": 9}


def _items(value: Any) -> list[Any]:
    """A PHP array that is a list (btstore and stored values may come as ``{0: .., 1: ..}``)."""
    if isinstance(value, dict):
        return list(value.values())
    return list(value or [])


# -- what other modules report (TaskNotify) ----------------------------------------------------------------------------
def _buffer(world: World, uid: int) -> dict[str, Any] | None:
    """The pending quest events of the character's connection (``TaskManager``'s data buffer and check flags)."""
    session = world.session_of(uid)
    if session is None:
        return None
    buf: dict[str, Any] = session.values.setdefault(
        "task.buf", {"check_accept": False, "check_can_accept": False, "data": {}}
    )
    return buf


def _add_data(buf: dict[str, Any], kind: int, data: dict[int, int]) -> None:
    target = buf["data"].setdefault(kind, {})
    for key, num in data.items():
        target[key] = target.get(key, 0) + num


def notify_operate(world: World, uid: int, operate: int, num: int = 1) -> None:
    """``TaskNotify::operate``"""
    buf = _buffer(world, uid)
    if buf is not None:
        _add_data(buf, DataType.OPERATE, {operate: num})
        buf["check_accept"] = True


def notify_beat_army(world: World, uid: int, army_id: int, grade: str) -> None:
    """``TaskNotify::beatArmy``"""
    buf = _buffer(world, uid)
    if buf is not None:
        _add_data(buf, DataType.ARMY, {army_id: 1})
        buf["data"].setdefault(DataType.BEAT_ARMY_LEVEL, []).append((army_id, grade))
        buf["check_accept"] = buf["check_can_accept"] = True


def notify_pass_copy(world: World, uid: int) -> None:
    """``TaskNotify::passCopy``"""
    buf = _buffer(world, uid)
    if buf is not None:
        buf["check_can_accept"] = True


def notify_level_change(world: World, uid: int) -> None:
    """``TaskNotify::userLevelChange`` / ``userPrestigeChange``"""
    buf = _buffer(world, uid)
    if buf is not None:
        buf["check_accept"] = buf["check_can_accept"] = True


def notify_item_change(world: World, uid: int) -> None:
    """``TaskNotify::itemChange`` / ``heroUpgrade``"""
    buf = _buffer(world, uid)
    if buf is not None:
        buf["check_accept"] = True


notify_hero_upgrade = notify_item_change


# -- the quest book ----------------------------------------------------------------------------------------------------
class QuestBook:
    """``TaskManager``, for one character."""

    def __init__(self, world: World, uid: int, *, check: bool = True) -> None:
        from . import user

        self.world, self.uid = world, uid
        self.tasks: dict[int, dict[str, Any]] = world.table("TASKS")
        #: What the player did during this request (``TaskManager``'s data buffer), for ``check_accept``.
        self.data: dict[int, Any] = {}
        fields = user.get_fields(world, uid, ["utid", "prestige_num"])
        self.utid, self.prestige = int(fields["utid"]), int(fields["prestige_num"])
        self.level = user.master_level(world, uid)
        self.accept: dict[int, dict[str, Any]] = {}
        self.can_accept: dict[int, dict[str, Any]] = {}
        self.unaccept: dict[int, dict[str, Any]] = {}
        self.complete_: dict[int, dict[str, Any]] = {}
        self.main_complete: dict[int, dict[str, Any]] = {}
        self._reset_date_tasks()
        self._load(check)

    # -- loading (loadFromDB, initUnacceptOrCanAccept, checkAccept) --------------------------------------------
    def _load(self, check: bool) -> None:
        rows = self.world.database.select(TABLE, ["kid", "taskId", "status", "va_task"],
                                          [("uid", "=", self.uid), ("status", ">", Status.DELETE)],
                                          order_by=[("kid", True)])
        by_task: dict[int, list[dict[str, Any]]] = {}
        for row in rows:
            by_task.setdefault(int(row["taskId"]), []).append(row)
        for task_id, task_rows in by_task.items():
            if task_id not in self.tasks:
                continue
            state = self._state(task_rows)
            if state["status"] in (Status.ACCEPT, Status.CAN_SUBMIT):
                self.accept[task_id] = {"taskId": task_id, **state}
            elif state["status"] == Status.COMPLETE:
                entry = {"taskId": task_id, "completeNum": state["completeNum"]}
                if state["completeNum"] >= int(self.tasks[task_id]["repeatNum"]):
                    self._done_group(task_id)[task_id] = entry
                elif self.can_accept_task(task_id):
                    self.can_accept[task_id] = entry
                else:
                    self.unaccept[task_id] = entry
        for task_id in self.tasks:
            if task_id in self.main_complete or task_id in self.complete_ or task_id in self.accept \
                    or task_id in self.unaccept or task_id in self.can_accept:
                continue
            entry = {"taskId": task_id, "completeNum": 0}
            (self.can_accept if self.can_accept_task(task_id) else self.unaccept)[task_id] = entry
        if check:
            self.check_accept()

    @staticmethod
    def _state(rows: list[dict[str, Any]]) -> dict[str, Any]:
        """``getState``. Unlike rpcfw, a taken quest's row keeps CAN_SUBMIT once its goal is reached (rpcfw kept that
        in the session), so a reloaded book still knows what the client was told."""
        status, complete_num, kid, va_task = Status.UNSUPPORTED, 0, 0, []
        for row in rows:
            if int(row["status"]) == Status.COMPLETE:
                complete_num += 1
            elif int(row["status"]) in (Status.CAN_SUBMIT, Status.ACCEPT):
                status, kid, va_task = int(row["status"]), int(row["kid"]), _items(row["va_task"])
        if complete_num and status == Status.UNSUPPORTED:
            status = Status.COMPLETE
        return {"status": status, "completeNum": complete_num, "va_task": va_task, "kid": kid}

    def _done_group(self, task_id: int) -> dict[int, dict[str, Any]]:
        return self.main_complete if int(self.tasks[task_id]["mainType"]) == MainType.MAIN else self.complete_

    def _reset_date_tasks(self) -> None:
        """``checkDateTask`` / ``delDateTaskById``: daily, weekly and monthly quests done in an earlier period can
        be done again. (Weeks and months here follow the calendar, from the 04:00 day start; rpcfw used its own
        offsets for those, which are not ported.)"""
        now = time.time()
        periodic = [tid for tid, t in self.tasks.items()
                    if int(t["mainType"]) in (MainType.DAY, MainType.WEEK, MainType.MONTH)]
        if not periodic:
            return
        rows = self.world.database.select(TABLE, ["kid", "taskId", "complete_time"],
                                          [("uid", "=", self.uid), ("taskId", "IN", periodic),
                                           ("status", "=", Status.COMPLETE)])
        for row in rows:
            kind = int(self.tasks[int(row["taskId"])]["mainType"])
            if not _same_period(kind, int(row["complete_time"]), now):
                self.world.database.update(TABLE, {"status": Status.DELETE}, [("kid", "=", row["kid"])])

    # -- conditions --------------------------------------------------------------------------------------------
    def can_accept_task(self, task_id: int) -> bool:
        """``isCanAccept`` + ``AcceptCondition::check``"""
        from . import user

        task = self.tasks[task_id]
        if task["isClose"]:
            return False
        for kind, cond in task["condition"].items():
            kind = int(kind)
            if kind == AcceptType.IS_REWARD:
                if cond:
                    return False
            elif kind == AcceptType.LEVEL:
                if not int(cond[0]) <= self.level <= int(cond[1]):
                    return False
            elif kind == AcceptType.GENDER:
                if user.USER_INFO[self.utid][0] != int(cond[0]):
                    return False
            elif kind == AcceptType.PRESTIGE:
                if not int(cond[0]) <= self.prestige <= int(cond[1]):
                    return False
            elif kind == AcceptType.SUCCESS:
                from . import achievements

                if not int(cond[0]) <= achievements.points_of(self.world, self.uid) <= int(cond[1]):
                    return False
            elif kind == AcceptType.PERIOD:
                if not int(cond[0]) <= time.time() <= int(cond[1]):
                    return False
            elif kind == AcceptType.PRE_TASK_ID:
                if not self.is_complete([int(t) for t in _items(cond)]):
                    return False
            elif kind == AcceptType.BEAT_ARMY:
                from . import copy

                if any(copy.is_enemy_defeated(self.world, self.uid, int(a)) == 0 for a in _items(cond)):
                    return False
            elif kind == AcceptType.COPY:
                # Copy::isCopyOver answers "already", "no" or "yes", all true in PHP: this never refuses. (Its
                # side effect, marking a finished copy as passed, waits for the next save in rpcfw; skipped here.)
                pass
            else:
                return False
        return True

    def drop_tables(self, army_id: int) -> list[Any]:
        """``getDptInAccept``: the drop tables accepted quests add to an army."""
        tables = []
        for task_id in self.accept:
            table = self.tasks[task_id].get("dropTable") or {}
            if isinstance(table, dict) and army_id in table:
                tables.append(table[army_id])
        return tables

    def is_complete(self, task_ids: list[int]) -> bool:
        """``isComplete``: each quest was handed in at least once."""
        for task_id in task_ids:
            for group in (self.accept, self.can_accept, self.unaccept, self.complete_, self.main_complete):
                if task_id in group:
                    if not group[task_id]["completeNum"]:
                        return False
                    break
            else:
                return False
        return True

    def _progress(self, task_id: int, va_task: list[dict[str, Any]]) -> tuple[bool, bool, list[dict[str, Any]]]:
        """``CompleteCondition::checkAndUpdate``: (can submit, progress changed, new progress)."""
        task = self.tasks[task_id]
        kind, cond = int(task["taskType"]), task["complete"]
        if kind == CompleteType.FIND_NPC:
            return True, False, va_task
        if kind == CompleteType.LOGIN:
            return self._login_progress(cond, va_task)
        goal = {int(k): v for k, v in (cond.items() if isinstance(cond, dict) else enumerate(cond))}
        if kind in (CompleteType.BEAT_ARMY, CompleteType.OPERATE):
            data_type = DataType.ARMY if kind == CompleteType.BEAT_ARMY else DataType.OPERATE
            new, additive = self.data.get(data_type, {}), True
        elif kind == CompleteType.BEAT_ARMY_LEVEL:
            data_type, additive, new = DataType.BEAT_ARMY_LEVEL, True, {}
            for army_id, grade in self.data.get(DataType.BEAT_ARMY_LEVEL, []):
                if army_id in goal and APPRAISAL[grade] <= APPRAISAL[str(goal[army_id][1])]:
                    new[army_id] = new.get(army_id, 0) + 1
            goal = {a: v[0] for a, v in goal.items()}
        elif kind in (CompleteType.ITEM, CompleteType.BEAT_ARMY_ITEM):
            from . import bag

            data_type, additive = DataType.ITEM, False
            the_bag = bag.Bag(self.world, self.uid)
            new = {tid: the_bag.item_num_by_template(tid) for tid in goal}
        elif kind == CompleteType.BUILDING_UPGRADE:
            data_type, additive = DataType.BUILDING_UPGRADE, False
            from . import sailboat

            new = {cabin: sailboat.cabin_level(self.world, self.uid, int(cabin)) for cabin in goal}
        elif kind == CompleteType.USER_PROPERTY:
            data_type, additive = DataType.USER_PROPERTY, False
            current = {1: self.level, 2: self.prestige}
            new = {k: current[k] for k in goal if k in current}
        elif kind == CompleteType.HERO_UPGRADE:
            data_type, additive = DataType.HERO_UPGRADE, False
            rows = self.world.database.select("t_hero", ["htid", "level"],
                                              [("uid", "=", self.uid), ("htid", "IN", list(goal))])
            levels = {int(r["htid"]): int(r["level"]) for r in rows}
            new = {htid: levels.get(htid, 0) for htid in goal}
        else:
            return False, False, va_task
        goal = {k: int(v) for k, v in goal.items()}
        changed, progress = _merge(va_task, data_type, goal, new, additive)
        changed = self._special(data_type, progress) or changed
        done = all(any(p["type"] == data_type and int(p["key"]) == key and int(p["value"]) >= num for p in progress)
                   for key, num in goal.items())
        return done, changed, progress

    def _cabin_open(self, operate: int) -> bool:
        from . import sailboat

        cabin = sailboat.OPERATE_CABINS.get(operate)
        return cabin is not None and sailboat.is_cabin_open(self.world, self.uid, cabin)

    def _special(self, data_type: int, progress: list[dict[str, Any]]) -> bool:
        """``CompleteCondition::$specialFunc``: operations that also count when already true (a second hero in the
        formation, being in a guild, a ship cabin being open)."""
        if data_type != DataType.OPERATE:
            return False
        changed = False
        for p in progress:
            if int(p["value"]) != 0:
                continue
            key = int(p["key"])
            if (key == OPERATE_FORMATION and len(formation_hids(self.world, self.uid)) > 1) or (
                key == OPERATE_JOIN_OR_CREATE_GUILD and self._in_guild()
            ) or self._cabin_open(key):
                p["value"] = 1
                changed = True
        return changed

    def _in_guild(self) -> bool:
        row = self.world.database.select_one("t_guild_member", ["guild_id"], [("uid", "=", self.uid)])
        return bool(row and int(row["guild_id"]))

    @staticmethod
    def _login_progress(cond: Any, va_task: list[Any]) -> tuple[bool, bool, list[Any]]:
        """``TaskCompleteType::LOGIN``: log in on N days of a period, or N days in a row. (No quest in this
        server's data uses it.)"""
        need_total, need_row, period = _items(cond)
        today = int(game_date(time.time()).replace("-", ""))
        dates = [d for d in va_task if isinstance(d, int)]
        changed = not dates or dates[-1] != today
        if changed:
            dates.append(today)
        if int(need_total):
            begin, end = (int(x) for x in _items(period))
            count = sum(1 for d in dates if begin <= d <= end)
            return count >= int(need_total), changed, dates
        best = run = 0
        previous: datetime | None = None
        for d in sorted(set(dates)):
            day = datetime.strptime(str(d), "%Y%m%d")
            run = run + 1 if previous is not None and day - previous == timedelta(days=1) else 1
            best, previous = max(best, run), day
        return best >= int(need_row), changed, dates

    def check_accept(self) -> dict[int, dict[str, Any]]:
        """``checkAccept``: update the progress of the taken quests."""
        modified = {}
        for task_id, task in list(self.accept.items()):
            done, changed, progress = self._progress(task_id, task["va_task"])
            old_status = task["status"]
            if done and task["status"] != Status.CAN_SUBMIT:
                task["status"] = Status.CAN_SUBMIT
                modified[task_id] = task
                task_status_switches(self.world, self.uid, task_id, Status.CAN_SUBMIT)
            elif not done and task["status"] == Status.CAN_SUBMIT:
                task["status"] = Status.ACCEPT
                modified[task_id] = task
            elif changed:
                modified[task_id] = task
            if changed or task["status"] != old_status:
                task["va_task"] = progress
                self.world.database.update(TABLE, {"va_task": progress, "status": task["status"]},
                                           [("kid", "=", task["kid"])])
        return modified

    def check_can_accept(self) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
        """``checkUnaccept`` + ``checkCanAccept``: (newly acceptable, no longer acceptable)."""
        newly = {t: self.unaccept.pop(t) for t in list(self.unaccept) if self.can_accept_task(t)}
        self.can_accept.update(newly)
        gone = {t: self.can_accept.pop(t) for t in list(self.can_accept)
                if t not in newly and not self.can_accept_task(t)}
        self.unaccept.update(gone)
        return newly, gone

    # -- actions -----------------------------------------------------------------------------------------------
    def _insert(self, task_id: int) -> dict[str, Any]:
        kid = self.world.database.next_id("kid")
        self.world.database.insert(TABLE, {"kid": kid, "taskId": task_id, "uid": self.uid, "complete_time": 0,
                                           "status": Status.ACCEPT, "va_task": []})
        return {"taskId": task_id, "kid": kid, "status": Status.ACCEPT, "va_task": []}

    def _take(self, task_id: int, entry: dict[str, Any]) -> dict[str, Any]:
        task = {**entry, **self._insert(task_id)}
        done, changed, progress = self._progress(task_id, [])
        task["va_task"] = progress
        if done:
            task["status"] = Status.CAN_SUBMIT
        if changed or done:
            self.world.database.update(TABLE, {"va_task": progress, "status": task["status"]},
                                       [("kid", "=", task["kid"])])
        self.accept[task_id] = task
        return task

    def take(self, task_id: int) -> dict[str, Any]:
        """``TaskManager::accept``"""
        if len(self.accept) >= MAX_ACCEPTED_NUM:
            raise RpcError("fake", "too many quests taken")
        if task_id not in self.can_accept:
            return {"ret": "not_exist", "res": {}}
        task = self._take(task_id, self.can_accept.pop(task_id))
        return {"ret": "ok", "res": task}

    def take_reward_tasks(self, task_ids: list[int]) -> list[dict[str, Any]]:
        """``acceptRewardTask``: quests given by another quest are taken straight away."""
        taken = []
        for task_id in task_ids:
            if task_id not in self.tasks or not self.tasks[task_id]["condition"].get(AcceptType.IS_REWARD):
                raise RpcError("sys", f"quest {task_id} is not a reward quest")
            if task_id in self.accept:
                continue
            if task_id not in self.unaccept:
                raise RpcError("sys", f"reward quest {task_id} already done")
            taken.append(self._take(task_id, self.unaccept.pop(task_id)))
        return taken

    def hand_in(self, task_id: int) -> dict[str, Any]:
        """``TaskManager::complete``"""
        from . import bag

        if task_id not in self.accept or self.accept[task_id]["status"] != Status.CAN_SUBMIT:
            return {"ret": "not_exist", "res": {}}
        config = self.tasks[task_id]
        the_bag = bag.Bag(self.world, self.uid)
        if int(config["taskType"]) in (CompleteType.ITEM, CompleteType.BEAT_ARMY_ITEM):
            items = {int(k): int(v) for k, v in config["complete"].items()}
            if not the_bag.delete_many_by_template(items):
                raise RpcError("fake", "quest items missing")
        task = self.accept.pop(task_id)
        self.world.database.update(TABLE, {"complete_time": int(time.time()), "status": Status.COMPLETE},
                                   [("kid", "=", task["kid"])])
        task["completeNum"] += 1
        task["status"] = Status.COMPLETE
        new_can_accept = []
        if int(config["repeatNum"]) <= task["completeNum"]:
            self._done_group(task_id)[task_id] = task
        elif self.can_accept_task(task_id):
            self.can_accept[task_id] = task
            new_can_accept.append(task)
        else:
            self.unaccept[task_id] = task
        next_id = int(config["nextTaskId"])
        if next_id and next_id in self.unaccept and self.can_accept_task(next_id):
            self.can_accept[next_id] = self.unaccept.pop(next_id)
            new_can_accept.append(self.can_accept[next_id])
        newly, _ = self.check_can_accept()
        new_can_accept += [t for t in newly.values() if t not in new_can_accept]
        reward = self._reward(task_id, the_bag)
        reward_tasks = reward.pop("taskId")
        reward["task"] = {"canAccept": new_can_accept, "accept": self.take_reward_tasks(reward_tasks),
                          "complete": [task]}
        reward["item"] = the_bag.update()
        return {"ret": "ok", "res": reward}

    def abandon(self, task_id: int) -> dict[str, Any]:
        """``TaskManager::abandon``"""
        from . import bag, item

        if task_id not in self.accept:
            return {"ret": "not_exist", "res": {}}
        config = self.tasks[task_id]
        if int(config["abandon"]) != 1:
            raise RpcError("fake", f"quest {task_id} cannot be abandoned")
        items: dict[int, Any] = {}
        if int(config["taskType"]) in (CompleteType.ITEM, CompleteType.BEAT_ARMY_ITEM):
            # rpcfw read the wrong table here and never removed anything; this removes the quest items as meant.
            the_bag = bag.Bag(self.world, self.uid)
            for tid, num in config["complete"].items():
                if item.item_type(self.world, int(tid)) == item.MISSION:
                    for _ in range(int(num)):
                        if not the_bag.delete_by_template(int(tid), 1):
                            break
            items = the_bag.update()
        task = self.accept.pop(task_id)
        self.world.database.update(TABLE, {"status": Status.DELETE}, [("kid", "=", task["kid"])])
        new_can_accept = []
        if self.can_accept_task(task_id):
            entry = {**task, "status": Status.CAN_ACCEPT}
            self.can_accept[task_id] = entry
            new_can_accept.append(entry)
        else:
            self.unaccept[task_id] = {"taskId": task_id, "completeNum": task["completeNum"]}
        return {"ret": "ok", "res": {"item": items, "task": {"canAccept": new_can_accept}}}

    # -- rewards (TaskReward) ----------------------------------------------------------------------------------
    def _reward(self, task_id: int, the_bag: Any) -> dict[str, Any]:
        from . import bag, hero, user

        reward = self.tasks[task_id]["reward"]
        kinds = {int(k): v for k, v in reward["type"].items()}
        per_level = int(reward["count"]) == REWARD_LEVEL
        result: dict[str, Any] = {"title": [int(t) for t in _items(kinds.get(RewardType.TITLE))]}
        from . import achievements, chat_template

        for title_id in result["title"]:
            achievements.add_title(self.world, self.uid, title_id)  # EnAchievements::addNewTitle
        exp = int(kinds.get(RewardType.EXP, 0))
        old_level = self.level
        result["heroes"] = self._hero_exp(exp, per_level) if exp else []
        result["taskId"] = [int(t) for t in _items(kinds.get(RewardType.TASK_ID))]
        drop_id = int(kinds.get(RewardType.DROPTABLE_ID, 0))
        if drop_id:
            dropped = bag.drop_items(self.world, drop_id, self.uid)
            the_bag.add_items(dropped, True)
            chat_template.items_gained(self.world, self.uid, dropped)  # sendCommonItem
        rate = old_level if per_level else 1
        new_heroes = [int(h) for h in _items(kinds.get(RewardType.HERO))
                      if hero.add_new_hero_to_pub(self.world, self.uid, int(h))]
        fields = ["belly_num", "prestige_num", "experience_num", "food_num"]
        before = user.get_fields(self.world, self.uid, fields)
        for kind, column in ((RewardType.BELLY, "belly_num"), (RewardType.EXPERIENCE, "experience_num"),
                             (RewardType.FOOD, "food_num"), (RewardType.PRESTIGE, "prestige_num")):
            amount = int(kinds.get(kind, 0)) * rate
            if amount:
                user.add_resource(self.world, self.uid, column, amount)
        after = user.get_fields(self.world, self.uid, fields)
        result["user"] = {k: (after[k] if after[k] != before[k] else 0) for k in fields}
        result["RewardHeroes"] = new_heroes
        if after["prestige_num"] != before["prestige_num"]:
            self.prestige = int(after["prestige_num"])
            notify_level_change(self.world, self.uid)
        return result

    def _hero_exp(self, exp: int, per_level: bool) -> list[dict[str, int]]:
        """``addExpToFormationHero``: the main character and the heroes in the current formation gain exp."""
        from . import hero

        master = hero.master_row(self.world, self.uid)
        rows = [master] + [r for hid in formation_hids(self.world, self.uid)
                           if hid != master["hid"] and (r := hero.get_row(self.world, hid)) is not None]
        result = []
        for row in rows:
            hero.add_exp(self.world, row, exp * (int(row["level"]) if per_level else 1),
                         master_level=int(master["level"]))
            result.append({"hid": int(row["hid"]), "exp": int(row["exp"]), "level": int(row["level"])})
        if int(master["level"]) != self.level:
            self.level = int(master["level"])
            notify_level_change(self.world, self.uid)
        return result

    def repair(self) -> None:
        """``fixCompleteTask``: give rewards an older version may have missed (heroes, follow-up quests).
        rpcfw then closed the connection so the client would reload; nothing here is cached, so it goes on."""
        from . import hero

        dropped = {int(r["taskId"]) for r in self.world.database.select(
            TABLE, ["taskId"], [("uid", "=", self.uid), ("status", "=", Status.DELETE)])}
        for task_id in list(self.main_complete) + list(self.complete_):
            kinds = {int(k): v for k, v in self.tasks[task_id]["reward"]["type"].items()}
            for htid in _items(kinds.get(RewardType.HERO)):
                hero.add_new_hero_to_pub(self.world, self.uid, int(htid))
            for follow in (int(t) for t in _items(kinds.get(RewardType.TASK_ID))):
                if follow not in self.accept and not self.is_complete([follow]) and follow not in dropped \
                        and follow in self.unaccept:
                    self.take_reward_tasks([follow])

    def all_tasks(self) -> dict[str, list[dict[str, Any]]]:
        """``getAllTask`` (``complete`` holds only the main-story quests)."""
        return {"accept": list(self.accept.values()), "canAccept": list(self.can_accept.values()),
                "complete": list(self.main_complete.values())}


def _merge(progress: list[dict[str, Any]], data_type: int, goal: dict[int, int], new: dict[int, int],
           additive: bool) -> tuple[bool, list[dict[str, Any]]]:
    """``CheckAndGetNewData``"""
    changed = False
    by_key = {int(p["key"]): dict(p) for p in progress if isinstance(p, dict)}
    for key in goal:
        if key not in by_key:
            by_key[key] = {"type": data_type, "key": key, "value": 0}
            changed = True
    for key, num in new.items():
        if key not in by_key or num < 0:
            continue
        if additive:
            by_key[key]["value"] = int(by_key[key]["value"]) + num
            changed = True
        elif int(by_key[key]["value"]) != num:
            by_key[key]["value"] = num
            changed = True
    return changed, list(by_key.values())


def _same_period(main_type: int, then: int, now: float) -> bool:
    a = datetime.fromtimestamp(max(then - DAY_OFFSET, 86400))
    b = datetime.fromtimestamp(now - DAY_OFFSET)
    if main_type == MainType.DAY:
        return a.date() == b.date()
    if main_type == MainType.WEEK:
        return a.isocalendar()[:2] == b.isocalendar()[:2]
    return (a.year, a.month) == (b.year, b.month)


def formation_hids(world: World, uid: int) -> list[int]:
    """``EnFormation::getFormationHids``: the heroes standing in the current formation."""
    from . import formation, user

    fid = user.get_fields(world, uid, ["cur_formation"])["cur_formation"]
    row = world.database.select_one(formation.TABLE, None, [("uid", "=", uid), ("fid", "=", fid)])
    if row is None:
        return []
    return [int(row[f"hid{i}"]) for i in range(1, 10) if int(row[f"hid{i}"])]


#: 🧪 The quest chain as the client has it (``task.xml``): this server's ``TASKS`` had cut the arena quest 1019 ("Đấu
#: trường", level 14) out of the main chain (11010 -> 1037, 1019 behind a quest that does not exist).
#: Quest -> (previous quest, next quest).
CHAIN_REPAIRS = {11010: (11009, 1019), 1019: (11010, 1037), 1037: (1019, 1014)}


def patch_table(table: Any) -> None:
    """The ``TASKS`` table patch (``Btstore`` ``patches``): apply ``CHAIN_REPAIRS``."""
    for task_id, (previous, following) in CHAIN_REPAIRS.items():
        quest = table[task_id]
        quest["condition"][AcceptType.PRE_TASK_ID] = {0: previous}
        quest["nextTaskId"] = following


def task_status_switches(world: World, uid: int, task_id: int, status: int) -> None:
    """``SwitchLogic::taskStausChange``: features a quest unlocks when it reaches a status (btstore ``SWITCH``)."""
    from . import switch

    config = world.table("SWITCH").get(task_id)
    if config:
        opened = [int(c["type"]) for c in _items(config) if int(c["status"]) == status]
        if opened:
            switch.open_switches(world, uid, opened)


def accept_first_task(world: World, uid: int) -> None:
    """The first login's quest (``User::userLogin``)."""
    book = QuestBook(world, uid)
    result = book.take(INIT_TASK_ID)
    if result["ret"] == "ok":
        _after_accept(world, uid, INIT_TASK_ID, result["res"]["status"])


def _after_accept(world: World, uid: int, task_id: int, status: int) -> None:
    from . import copy

    copy.check_task_open_copy(world, uid, task_id)
    task_status_switches(world, uid, task_id, Status.ACCEPT)
    if status == Status.CAN_SUBMIT:
        task_status_switches(world, uid, task_id, Status.CAN_SUBMIT)


def _book(session: Session) -> QuestBook:
    assert session.uid is not None
    return QuestBook(session.world, session.uid)


#: Session key: the quests the client was last told it can take. rpcfw kept the whole quest book in the session;
#: this is the part needed to tell the client about quests that became (un)available later.
KNOWN_KEY = "task.canAccept"


def _remember(session: Session, book: QuestBook) -> None:
    session.values[KNOWN_KEY] = set(book.can_accept)


def _quest(book: QuestBook, task_id: Any) -> int:
    tid = int(task_id)
    if tid not in book.tasks:
        raise RpcError("fake", f"unknown quest {tid}")
    # Task::assertSameTown (the NPC must be in the player's town) is not ported: waiting on a decision.
    return tid


# -- RPC methods -------------------------------------------------------------------------------------------------------
@rpc("task.getAllTask")
def get_all_task(session: Session) -> dict[str, list[dict[str, Any]]]:
    book = _book(session)
    book.repair()
    _remember(session, book)
    return book.all_tasks()


@rpc("task.accept")
def accept(session: Session, task_id: Any) -> dict[str, Any]:
    book = _book(session)
    task_id = _quest(book, task_id)
    result = book.take(task_id)
    if result["ret"] == "ok":
        assert session.uid is not None
        _after_accept(session.world, session.uid, task_id, result["res"]["status"])
    _remember(session, book)
    return result


@rpc("task.abandon")
def abandon(session: Session, task_id: Any) -> dict[str, Any]:
    book = _book(session)
    result = book.abandon(_quest(book, task_id))
    _remember(session, book)
    return result


@rpc("task.complete")
def complete(session: Session, task_id: Any) -> dict[str, Any]:
    world, uid = session.world, session.uid
    assert uid is not None
    book = _book(session)
    task_id = _quest(book, task_id)
    result = book.hand_in(task_id)
    if result["ret"] == "ok":
        for task in result["res"]["task"]["accept"]:
            _after_accept(world, uid, int(task["taskId"]), task["status"])
        task_status_switches(world, uid, task_id, Status.COMPLETE)
        if int(world.table("TASKS")[task_id].get("comBroadcastContent") or 0) == 101:  # ChatTemplate::sendTaskEnd
            from . import chat_template

            chat_template.tagged(world, uid, chat_template.MSG_TASK_END_101, "task_id", task_id)
    _remember(session, book)
    return result


@rpc("task.checkDateTask")
def check_date_task(session: Session) -> None:
    """Daily quests reset at 04:00; the quest book does that whenever it is loaded, so this only reports it."""
    book = _book(session)
    known = session.values.get(KNOWN_KEY, set())
    _queue_update(session, book, can_accept={t: e for t, e in book.can_accept.items() if t not in known})
    _remember(session, book)


def _queue_update(session: Session, book: QuestBook, accept: dict[int, Any] | None = None,
                  can_accept: dict[int, Any] | None = None, unaccept: dict[int, Any] | None = None) -> None:
    update = {"accept": list((accept or {}).values()), "canAccept": list((can_accept or {}).values()),
              "unaccept": list((unaccept or {}).values())}
    if any(update.values()):
        session.values.setdefault("push.pending", []).append((PUSH_METHOD, update))


@registry.after_request
def task_update_hook(session: Session) -> None:
    """``TaskUpdate`` hook: re-check the quests after a request that reported something."""
    buf = session.values.pop("task.buf", None)
    if not buf or session.uid is None or not (buf["check_accept"] or buf["check_can_accept"]):
        return
    book = QuestBook(session.world, session.uid, check=False)
    book.data = buf["data"]
    accepted = book.check_accept() if buf["check_accept"] else {}
    newly: dict[int, Any] = {}
    gone: dict[int, Any] = {}
    known = session.values.get(KNOWN_KEY)
    if buf["check_can_accept"] and known is not None:
        newly = {t: e for t, e in book.can_accept.items() if t not in known}
        gone = {t: book.unaccept[t] for t in known if t in book.unaccept}
        _remember(session, book)
    _queue_update(session, book, accepted, newly, gone)
