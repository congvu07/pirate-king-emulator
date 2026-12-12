"""The starting tavern heroes' missing stats (🧪, asked for).

``User.cfg.php`` gives every new character four heroes: Igaram (10062), Sayo (10024), Yorki (10021) and Robson
(10066). The 2022 ``CREATURES`` table (``content/legacy_stats.py``) raised Igaram and Robson to one template
(strength 11,600, agility 12,700, intelligence 11,000; attacks 312 / 334 / 280) but left Yorki at 0 and Sayo at 10 in
all three, with no attack at all: their hero screen showed 0 for every stat, and rebirths, which add to those bases,
showed nothing gained. They take the same template here, copied from Igaram's row, in both the server's table
(battle) and the client's ``heroes.xml`` (hero screen). Their own skills, hp, defences and growth on rebirth stay.
"""

from __future__ import annotations

import re
from typing import Any

#: The hero whose stats are the template, and the heroes that take them.
TEMPLATE, FILLED = 10062, (10021, 10024)
#: ``CREATURES`` columns: strength, agility, intelligence (26-28), the three attacks (29-31) and their growth per
#: level (90-92).
COLUMNS = (26, 27, 28, 29, 30, 31, 90, 91, 92)
#: The same stats in the client's ``heroes.xml``.
ATTRIBUTES = ("strength", "agile", "intelligence", "phyAttack", "killAttack", "mgcAttack", "phyAtkIcs",
              "killAtkIcs", "mgcAtkIcs")


def patch_creatures(creatures: Any) -> None:
    """The btstore patch for ``CREATURES``."""
    template = creatures.get(TEMPLATE)
    if template is None:
        return
    for htid in FILLED:
        row = creatures.get(htid)
        if row is not None:
            for column in COLUMNS:
                if column in template:
                    row[column] = template[column]


def patch_heroes_xml(data: bytes) -> bytes:
    """``heroes.xml`` with the same stats for the filled heroes."""
    found = re.search(rb'<heroes htid="%d"[^>]*>' % TEMPLATE, data)
    if found is None:
        return data
    values = {name: re.search(rb'\s%s="([^"]*)"' % name.encode(), found.group(0)) for name in ATTRIBUTES}

    def fill(match: re.Match[bytes]) -> bytes:
        tag = match.group(0)
        for name, value in values.items():
            if value is not None:
                tag = re.sub(rb'(\s%s=")[^"]*(")' % name.encode(), rb"\g<1>" + value.group(1) + rb"\g<2>", tag)
        return tag

    for htid in FILLED:
        data = re.sub(rb'<heroes htid="%d"[^>]*>' % htid, fill, data)
    return data
