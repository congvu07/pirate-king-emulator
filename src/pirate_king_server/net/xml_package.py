"""Repairs to the client's XML package (``assets/xmls/xmls.txt``, a zip of 431 tables), made as it is served.

Flash Player's XML parser forgave three faults in it that Ruffle's does not, which stops the client at "Đang phân
rã xml" (unpacking the XML):

* ``itemconfig.xml``: an item lacks the space between two attributes (``name="..."info="..."``);
* ``mounts.xml``, ``worldResBattleTimeConfig.xml``: comments written in GBK inside a UTF-8 file.

The client ignores comments, so they are all removed; a missing space before an attribute is put back; byte-order
marks are dropped. The copy in ``client/`` stays as it was; the repaired package is built once per file version.

``itemconfig.xml``'s item texts are cleaned up (``content/item_text.py``): the names and descriptions the repack
left in Chinese are put into English, and every description's punctuation and line breaks are tidied. The battle
texts left in Chinese (``buffer.xml``'s statuses, a few of ``skill.xml``'s texts) are put into English as well
(``content/battle_text.py``), and so are ``guide.xml``'s tutorial tips (``content/guide_text.py``) and the 18
army names ``army.xml`` has in Chinese (``content/army_names.py``). Two starting heroes' blank stats in
``heroes.xml`` are filled (``content/starter_heroes.py``). The other enemy texts still in Chinese (army lines,
three elite copies, enemy heroes in ``heroes.xml`` and ``boatBattle_hero.xml``) get the client's own Vietnamese
for the same character, or English (``content/enemy_text.py``).

One change of rule is made here too (🧪 not in the original): ``vip.xml``'s ``skipCopy``, the round from which the
"Hoàn thành" (finish) button may skip a campaign fight's playback (15 at VIP 0, 5 at the starting VIP 9), is set to
0 for every VIP level, so the playback can always be skipped. The client alone applies it; the fight's outcome is
decided by the server before the playback starts either way.

``roomconfig.xml``'s training rates (``expRate_pergrade``) are made the server's (``train.EXP_RATES``): the client
counts a training crewmate's experience itself, and had 50000 for the "Kuja" mode where the server's data has
2099999999, so it showed the crewmate far below its real level.
"""

from __future__ import annotations

import html
import io
import logging
import re
import zipfile
from pathlib import Path

log = logging.getLogger(__name__)

PACKAGE = "assets/xmls/xmls.txt"
_COMMENT = re.compile(rb"<!--.*?-->", re.DOTALL)
#: A closing quote directly followed by the next attribute.
_GLUED_ATTRIBUTE = re.compile(rb'"(?=[A-Za-z_][\w.\-]*=")')
_BOM = b"\xef\xbb\xbf"
_SKIP_COPY = re.compile(rb'skipCopy="\d*"')
_EXP_RATES = re.compile(rb"<expRate_pergrade>[\d,]*</expRate_pergrade>")
_cache: dict[Path, tuple[tuple[int, int], bytes]] = {}


def repair_xml(data: bytes) -> bytes:
    if data.startswith(_BOM):
        data = data[len(_BOM):]
    data = _COMMENT.sub(b"", data)
    return _GLUED_ATTRIBUTE.sub(b'" ', data)


_ITEM_ATTRIBUTE = re.compile(rb'(\s)([A-Za-z_][\w]*)="([^"]*)"')


def clean_items(data: bytes) -> bytes:
    """``itemconfig.xml`` with its items' texts in English where they were Chinese, and tidied."""
    from ..content.item_text import TEXT_ATTRIBUTES, clean

    def one(match: re.Match[bytes]) -> bytes:
        name = match.group(2).decode("ascii")
        if not TEXT_ATTRIBUTES.match(name):
            return match.group(0)
        raw = match.group(3).decode("utf-8")
        text = html.unescape(raw)
        cleaned = clean(name, text)
        if cleaned == text:
            return match.group(0)
        return match.group(1) + match.group(2) + b'="' + _escape(cleaned) + b'"'

    start = data.find(b"<items")
    if start < 0:
        return data
    return data[:start] + _ITEM_ATTRIBUTE.sub(one, data[start:])


def _escape(text: str) -> bytes:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").encode()


def text_tables() -> dict[str, tuple[bytes, dict[str, dict[str, str]]]]:
    """Every ``content/`` text table, merged per file and attribute (the earliest row tag a file's tables name)."""
    from ..content import army_names, battle_text, enemy_text, guide_text

    merged: dict[str, tuple[bytes, dict[str, dict[str, str]]]] = {}
    for tables in (battle_text.TABLES, guide_text.TABLES, army_names.TABLES, enemy_text.TABLES):
        for filename, (tag, attributes) in tables.items():
            known_tag, known = merged.get(filename, (tag, {}))
            joined = {name: {**known.get(name, {}), **table} for name, table in attributes.items()}
            merged[filename] = (known_tag, {**known, **joined})
    return merged


def translate_battle_texts(filename: str, data: bytes) -> bytes:
    """``buffer.xml`` / ``skill.xml`` / ``guide.xml`` with the texts listed in ``content/battle_text.py`` and
    ``content/guide_text.py`` in English."""
    tag, attributes = text_tables()[filename]

    def one(match: re.Match[bytes]) -> bytes:
        table = attributes.get(match.group(2).decode("ascii"))
        if table is None:
            return match.group(0)
        english = table.get(html.unescape(match.group(3).decode("utf-8")))
        if english is None:
            return match.group(0)
        return match.group(1) + match.group(2) + b'="' + _escape(english) + b'"'

    start = data.find(tag)
    if start < 0:
        return data
    return data[:start] + _ITEM_ATTRIBUTE.sub(one, data[start:])


def repair_package(data: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            content = src.read(info)
            if info.filename.lower().endswith(".xml"):
                content = repair_xml(content)
            if info.filename.lower() == "itemconfig.xml":
                content = clean_items(content)
            if info.filename in text_tables():
                content = translate_battle_texts(info.filename, content)
            if info.filename.lower() == "heroes.xml":  # the starting heroes' missing stats (content/starter_heroes.py)
                from ..content.starter_heroes import patch_heroes_xml

                content = patch_heroes_xml(content)
            if info.filename.lower() == "vip.xml":
                content = _SKIP_COPY.sub(b'skipCopy="0"', content)
            if info.filename.lower() == "roomconfig.xml":
                from ..modules.train import EXP_RATES

                rates = ",".join(str(rate) for rate in EXP_RATES).encode()
                content = _EXP_RATES.sub(b"<expRate_pergrade>" + rates + b"</expRate_pergrade>", content)
            dst.writestr(zipfile.ZipInfo(info.filename, date_time=info.date_time), content,
                         compress_type=zipfile.ZIP_DEFLATED)
    return out.getvalue()


def served(path: Path) -> bytes:
    """The repaired package for ``path``, rebuilt when the file changes."""
    stat = path.stat()
    key = (stat.st_size, stat.st_mtime_ns)
    cached = _cache.get(path)
    if cached is None or cached[0] != key:
        cached = (key, repair_package(path.read_bytes()))
        _cache[path] = cached
        log.info("repaired the client's XML package (%d bytes)", len(cached[1]))
    return cached[1]
