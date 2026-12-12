"""The 2013 monster and hero stats, put back over the btstore ``CREATURES`` table.

The VM's ``data/btstore/CREATURES`` was rewritten on 2022-10-23, long after the rest of the data (2015-2017), and
many of its numbers look edited by whoever ran the server: a level-6 Marine in the prologue (1000112) has 50,000 hp,
which no character of that level can beat. ``data/btscache/CREATURES.php`` is a 2013 copy of the same table (rpcfw's
``var_export`` cache, read here as text, never run). For every creature in both, the stat columns below take the
2013 value; skills, names and the ~17,600 creatures added later keep the 2022 data.

Which numbers to trust is the user's choice, recorded in docs/progress.md: first "use the 2013 value for now", then
"keep the 2022 value". The restore is off unless ``PK_LEGACY_STATS=1``. Mixing the two was the worst of both: only
some columns came back, so heroes kept 2022 boosts the restore missed (final damage ratios up to 100000 on starting
tavern heroes) against weakened 2013 enemies, and won every fight in one hit.
"""

from __future__ import annotations

import logging
import pickle
import re
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

#: ``CREATURES`` columns restored: hp (24), the three aptitudes (26-28), attacks and defences (29-34), and the
#: other base stats up to 38; hp growth (80-82).
STAT_COLUMNS = frozenset((24, *range(26, 39), 80, 81, 82))
_CACHE_VERSION = 1
_ROW = re.compile(rb"^  (\d+) => $")
_FIELD = re.compile(rb"^    (\d+) => '?(-?[0-9.]+)'?,$")


def parse(path: Path) -> dict[int, dict[int, str]]:
    """The stat columns of each creature in a ``var_export`` dump of ``CREATURES``."""
    rows: dict[int, dict[int, str]] = {}
    current: dict[int, str] | None = None
    for line in path.read_bytes().splitlines():
        m = _ROW.match(line)
        if m:
            current = rows.setdefault(int(m.group(1)), {})
            continue
        m = _FIELD.match(line)
        if m and current is not None and int(m.group(1)) in STAT_COLUMNS:
            current[int(m.group(1))] = m.group(2).decode()
    return rows


def load(path: Path, cache_dir: Path | None = None) -> dict[int, dict[int, str]]:
    """:func:`parse`, cached as a pickle while the file is unchanged."""
    stat = path.stat()
    key = (_CACHE_VERSION, stat.st_size, stat.st_mtime_ns)
    cached = cache_dir / "CREATURES-2013.pickle" if cache_dir else None
    if cached is not None and cached.is_file():
        try:
            with cached.open("rb") as f:
                stored_key, value = pickle.load(f)
            if stored_key == key:
                return value  # type: ignore[no-any-return]
        except (OSError, pickle.UnpicklingError, EOFError, ValueError):
            log.warning("ignoring unreadable cache %s", cached)
    value = parse(path)
    if cached is not None:
        cached.parent.mkdir(parents=True, exist_ok=True)
        with cached.open("wb") as f:
            pickle.dump((key, value), f, protocol=pickle.HIGHEST_PROTOCOL)
    return value


def apply(creatures: Any, legacy: dict[int, dict[int, str]]) -> int:
    """Put the 2013 values into ``creatures`` (in place), keeping each value's 2022 type. Returns the count of
    values changed."""
    changed = 0
    for cid, stats in legacy.items():
        row = creatures.get(cid)
        if row is None:
            continue
        for col, old in stats.items():
            if col not in row:
                continue
            new = row[col]
            try:
                if float(new) == float(old):
                    continue
            except (TypeError, ValueError):
                continue
            row[col] = float(old) if isinstance(new, float) else (str(int(float(old))) if "." not in old else old)
            changed += 1
    return changed


def patcher(rpcfw_data: Path, cache_dir: Path | None = None) -> dict[str, Any]:
    """The ``patches`` argument of :class:`~.btstore.Btstore`: restores the 2013 stats when ``CREATURES`` loads.
    Empty when the 2013 copy is missing."""
    source = rpcfw_data / "btscache" / "CREATURES.php"
    if not source.is_file():
        log.warning("no 2013 creature table at %s: using the 2022 stats", source)
        return {}

    def patch(creatures: Any) -> None:
        count = apply(creatures, load(source, cache_dir))
        log.info("restored %d 2013 creature stats", count)

    return {"CREATURES": patch}


#: Creatures from this id up are monsters (heroes and their templates are below; the handful of low ids placed in
#: armies are heroes fighting on the enemy side).
FIRST_MONSTER = 1_000_000


def apply_monster_hp(creatures: Any, legacy: dict[int, dict[int, str]]) -> int:
    """🧪 Monster base hp (column 24) back to its 2013 value where the 2022 data raised it; every other stat, and
    every hero, keeps the 2022 data. Returns the count of monsters changed."""
    changed = 0
    for cid, stats in legacy.items():
        row = creatures.get(cid)
        if cid < FIRST_MONSTER or row is None or 24 not in stats or 24 not in row:
            continue
        try:
            new, old = float(row[24]), float(stats[24])
        except (TypeError, ValueError):
            continue
        if old < new:
            row[24] = old if isinstance(row[24], float) else str(int(old))
            changed += 1
    return changed


def monster_hp_patch(rpcfw_data: Path, cache_dir: Path | None = None) -> Any:
    """A ``CREATURES`` patch for :func:`apply_monster_hp`; ``None`` when the 2013 copy is missing."""
    source = rpcfw_data / "btscache" / "CREATURES.php"
    if not source.is_file():
        log.warning("no 2013 creature table at %s: monsters keep their 2022 hp", source)
        return None

    def patch(creatures: Any) -> None:
        log.info("restored the 2013 hp of %d monsters", apply_monster_hp(creatures, load(source, cache_dir)))

    return patch
