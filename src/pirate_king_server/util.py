"""Helpers from rpcfw's ``lib/Util.class.php``."""

from __future__ import annotations

import time

#: ``FrameworkConfig::FOUR_HOURS_SECOND``: the game day starts at 04:00 local time.
DAY_OFFSET = 4 * 3600


def game_date(timestamp: float, offset: int = DAY_OFFSET) -> str:
    """The game day ``timestamp`` belongs to, as ``YYYY-MM-DD``."""
    shifted = timestamp - offset
    if shifted < 86400:  # "never" (0) and the like; Windows' localtime() rejects negative times
        return "1970-01-01"
    return time.strftime("%Y-%m-%d", time.localtime(shifted))


def is_same_day(timestamp: float, offset: int = DAY_OFFSET, now: float | None = None) -> bool:
    """``Util::isSameDay``: whether ``timestamp`` falls in the current game day."""
    return game_date(timestamp, offset) == game_date(time.time() if now is None else now, offset)


def days_between(timestamp: float, offset: int = DAY_OFFSET, now: float | None = None) -> int:
    """``Util::getDaysBetween``: how many game days have begun since ``timestamp``'s."""
    import datetime

    now = time.time() if now is None else now
    start = datetime.date.fromisoformat(game_date(timestamp, offset))
    return (datetime.date.fromisoformat(game_date(now, offset)) - start).days
