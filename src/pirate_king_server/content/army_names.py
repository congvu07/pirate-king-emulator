"""Enemy army names as the client has them, put over the server's (btstore ``ARMY`` and ``ABYSS_ARMY``).

A fight's enemy side is named from the server's army row (``copy.attack``, the elite, hero, abyss and Impel Down
copies, bosses, ports, treasure ships ...), and the server's data has the Chinese originals: 5,109 of the 5,138
``ARMY`` names (Wapol is 瓦尔波) and 243 of the 298 ``ABYSS_ARMY`` names (those read as GBK misdecoded, e.g.
盏菏毓鼐). The Vietnamese client has its own names in ``army.xml`` / ``abyss_army.xml`` (``assets/xmls/xmls.txt``),
keyed by the same ids; a server name in Chinese takes the client's. 18 armies are in Chinese in the client too
(Punk Hazard's and the treasure-hunting pirates of copy 935): they are given English names here, on both sides
(``TABLES``, applied to the served ``army.xml`` by ``net/xml_package.py``).
"""

from __future__ import annotations

import html
import io
import logging
import re
import zipfile
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

PACKAGE = "assets/xmls/xmls.txt"
_CJK = re.compile(r"[㐀-鿿]")

#: Names in Chinese in the client as well.
ENGLISH: dict[str, str] = {
    "PH侦查小队（一）": "PH Scout Squad 1",
    "PH侦查小队（二）": "PH Scout Squad 2",
    "PH侦查小队（三）": "PH Scout Squad 3",
    "PH侦查小队（四）": "PH Scout Squad 4",
    "食人花（一）": "Man-eating Flower 1",
    "食人花（二）": "Man-eating Flower 2",
    "巨大龙": "Giant Dragon",
    "豹人马": "Leopard Centaur",
    "长颈鹿人马": "Giraffe Centaur",
    "变异花": "Mutant Flower",
    "半人马巡逻小队（一）": "Centaur Patrol 1",
    "半人马巡逻小队（二）": "Centaur Patrol 2",
    "茶胡子": "Brownbeard",
    "寻宝海贼": "Treasure-hunting Pirates",
}

#: For ``net/xml_package.translate_battle_texts``: the served ``army.xml``.
TABLES: dict[str, tuple[bytes, dict[str, dict[str, str]]]] = {"army.xml": (b"<army ", {"name": ENGLISH})}

#: btstore table -> the client file with its names, and that file's row tag.
SOURCES = {"ARMY": ("army.xml", "army"), "ABYSS_ARMY": ("abyss_army.xml", "abyss_army")}


def client_names(client_root: Path, filename: str, tag: str) -> dict[int, str]:
    """id -> name of ``filename``'s rows in the client's XML package (English where :data:`ENGLISH` has it)."""
    package = client_root / PACKAGE
    if not package.is_file():
        return {}
    with zipfile.ZipFile(io.BytesIO(package.read_bytes())) as z:
        if filename not in z.namelist():
            return {}
        text = z.read(filename).decode("utf-8", "replace")
    pattern = re.compile(r"<" + tag + r' id="(\d+)"[^>]*? name="([^"]*)"')
    names = {int(m.group(1)): html.unescape(m.group(2)) for m in pattern.finditer(text)}
    return {k: ENGLISH.get(v, v) for k, v in names.items()}


def rename(table: Any, names: dict[int, str]) -> int:
    """Put ``names`` over ``table``'s Chinese (or empty) ``name`` values, in place; the count changed."""
    changed = 0
    for army_id, row in table.items():
        current = row.get("name")
        new = names.get(int(army_id))
        if not new or _CJK.search(new):
            continue
        if not current or _CJK.search(str(current)):
            row["name"] = new
            changed += 1
    return changed


def patcher(client_root: Path) -> dict[str, Any]:
    """The ``patches`` argument of :class:`~.btstore.Btstore` for ``ARMY`` and ``ABYSS_ARMY``."""

    def make(table_name: str) -> Any:
        filename, tag = SOURCES[table_name]

        def patch(table: Any) -> None:
            count = rename(table, client_names(client_root, filename, tag))
            log.info("%s: %d army names taken from the client's %s", table_name, count, filename)

        return patch

    return {name: make(name) for name in SOURCES}
