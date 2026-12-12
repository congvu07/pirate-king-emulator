"""The main characters' experience table from the client (``level_up_exp.xml`` in ``assets/xmls/xmls.txt``).

The client draws the experience bar from its own ``level_up_exp.xml``. In this server's client, table 2 (main
characters, ``CREATURES`` ``expId`` 2) was lowered by its operator: level 30 needs 117,350 where the extracted
server's ``EXP_TBL`` asks 169,000. The server levelled by its table, so the bar went past 100% while the level stayed
(🧪 the server now follows the client, the table its players saw). Only table 2 is taken: the pet, gem, element and
guild tables (301-305, 401-402) differ too, up to 15 times, and are left as rpcfw had them until checked.
"""

from __future__ import annotations

import logging
import re
import zipfile
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

PACKAGE = "assets/xmls/xmls.txt"
FILE = "level_up_exp.xml"
#: ``EXP_TBL`` ids taken from the client
TABLES = (2,)
_ROW = re.compile(rb"<level_up_exp\b[^>]*>")
_ATTR = re.compile(rb'(\w+)="([^"]*)"')


def load(client_root: Path) -> dict[int, dict[int, int]]:
    """``id`` -> level -> experience for that level, from the client's package ({} when it is missing)."""
    package = client_root / PACKAGE
    if not package.is_file():
        return {}
    with zipfile.ZipFile(package) as z:
        if FILE not in z.namelist():
            return {}
        data = z.read(FILE)
    tables: dict[int, dict[int, int]] = {}
    for row in _ROW.findall(data):
        attrs = {k.decode(): v.decode("utf-8", "replace") for k, v in _ATTR.findall(row)}
        levels = {int(k[3:]): int(v) for k, v in attrs.items() if k.startswith("lv_") and v.strip().isdigit()}
        if attrs.get("id", "").isdigit() and levels:
            tables[int(attrs["id"])] = levels
    return tables


def patcher(client_root: Path) -> dict[str, Any]:
    """The ``patches`` argument of :class:`~.btstore.Btstore`: table 2 of ``EXP_TBL`` as the client has it."""

    def patch(exp_tbl: Any) -> None:
        client = load(client_root)
        for table_id in TABLES:
            if table_id in client and table_id in exp_tbl:
                exp_tbl[table_id].update(client[table_id])
                log.info("experience table %d taken from the client's %s", table_id, FILE)
            else:
                log.warning("experience table %d: not in the client's %s; the server's is kept", table_id, FILE)

    return {"EXP_TBL": patch}
