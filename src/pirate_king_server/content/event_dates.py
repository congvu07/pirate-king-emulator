"""🧪 Events that ended long ago run again: their end dates are moved to the end of 2030 (the user's choice).

The data's timed events all ended between 2022 and 2024, so the server refused them. Only the events of ported modules
are moved, each the last of its kind (earlier ones keep their dates, so two never run at once); every value keeps its
own format (Unix time as a number or text, ``YYYYmmddHHMMSS``, ``YYYY-mm-dd HH:MM:SS``).

* ``REWARD_GIFT``: the online-time gift (``modules/reward_gift.py``).
* ``REWARD_SIGNDAY``: the monthly sign-in (its last event, 5).
* ``SPEND_ACCUM``: the gold-spending rewards (``modules/spend.py``).
* ``JIERIHUODONG``: the last festival (132; no bonuses, card flipping off), so ``festival.getFestivalUserInfo``
  answers a running festival.
* ``JIERI_ZENGYI``: the festival bonus event (2, which ended in 2028).
* ``BOSS``: the world bosses (``modules/boss.py``).
* ``REWARD_SPRFEST_WELFARE``: the 7-day login gifts (``modules/reward.py``; one record, not rows).

Left alone: ``WORLDWAR`` (a schedule of rounds, not ported), ``REWARD_SUMMER`` (the client's own table is followed,
see ``status.py``), ``CHARGING_REWARD`` (already 2099).
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

log = logging.getLogger(__name__)

#: the new end: 2030-12-31 23:59:59, local time
END = datetime(2030, 12, 31, 23, 59, 59)
END_TS = int(END.timestamp())
#: table -> (begin field, end field)
EVENTS = {
    "REWARD_GIFT": ("begin", "end"),
    "REWARD_SIGNDAY": ("begin", "end"),
    "SPEND_ACCUM": ("begin_time", "end_time"),
    "JIERIHUODONG": ("festival_begin_date", "festival_end_date"),
    "JIERI_ZENGYI": ("festival_begin_date", "festival_end_date"),
    "BOSS": ("activity_start_time", "activity_end_time"),
    "REWARD_SPRFEST_WELFARE": ("begin_time", "end_time"),
}
#: tables where every row is moved (rows that run together, e.g. one per reward or boss)
ALL_ROWS = {"SPEND_ACCUM", "BOSS", "REWARD_GIFT"}


def to_time(value: Any) -> float:
    """A date value of the data, in Unix time."""
    text = str(value).strip().strip("'")
    if text.isdigit() and len(text) == 14:
        return datetime.strptime(text, "%Y%m%d%H%M%S").timestamp()
    if text.isdigit():
        return float(text)
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").timestamp()


def moved(value: Any) -> Any:
    """``END`` in the format of ``value``."""
    text = str(value).strip().strip("'")
    if text.isdigit() and len(text) == 14:
        new = END.strftime("%Y%m%d%H%M%S")
    elif text.isdigit():
        new = str(END_TS)
    else:
        new = END.strftime("%Y-%m-%d %H:%M:%S")
    return int(new) if isinstance(value, int) else new


def _patch(table_name: str) -> Any:
    begin_key, end_key = EVENTS[table_name]

    def patch(table: Any) -> None:
        if end_key in table:  # one record
            if to_time(table[end_key]) < END_TS:
                table[end_key] = moved(table[end_key])
            log.info("%s now ends %s", table_name, END.date())
            return
        rows = [(k, r) for k, r in table.items() if isinstance(r, dict) and end_key in r]
        if not rows:
            return
        if table_name not in ALL_ROWS:
            rows = [max(rows, key=lambda kr: to_time(kr[1][begin_key]))]
        for _key, row in rows:
            if to_time(row[end_key]) < END_TS:
                row[end_key] = moved(row[end_key])
        log.info("%s: %s now end %s", table_name, ", ".join(str(k) for k, _ in rows), END.date())

    return patch


def patcher() -> dict[str, Any]:
    """The ``patches`` argument of :class:`~.btstore.Btstore`."""
    return {name: _patch(name) for name in EVENTS}
