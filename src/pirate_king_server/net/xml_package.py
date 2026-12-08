"""Repairs to the client's XML package (``assets/xmls/xmls.txt``, a zip of 431 tables), made as it is served.

Flash Player's XML parser forgave three faults in it that Ruffle's does not, which stops the client at "Đang phân
rã xml" (unpacking the XML):

* ``itemconfig.xml``: an item lacks the space between two attributes (``name="..."info="..."``);
* ``mounts.xml``, ``worldResBattleTimeConfig.xml``: comments written in GBK inside a UTF-8 file.

The client ignores comments, so they are all removed; a missing space before an attribute is put back; byte-order
marks are dropped. The copy in ``client/`` stays as it was; the repaired package is built once per file version.

One change of rule is made here too (🧪 not in the original): ``vip.xml``'s ``skipCopy``, the round from which the
"Hoàn thành" (finish) button may skip a campaign fight's playback (15 at VIP 0, 5 at the starting VIP 9), is set to
0 for every VIP level, so the playback can always be skipped. The client alone applies it; the fight's outcome is
decided by the server before the playback starts either way.
"""

from __future__ import annotations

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
_cache: dict[Path, tuple[tuple[int, int], bytes]] = {}


def repair_xml(data: bytes) -> bytes:
    if data.startswith(_BOM):
        data = data[len(_BOM):]
    data = _COMMENT.sub(b"", data)
    return _GLUED_ATTRIBUTE.sub(b'" ', data)


def repair_package(data: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            content = src.read(info)
            if info.filename.lower().endswith(".xml"):
                content = repair_xml(content)
            if info.filename.lower() == "vip.xml":
                content = _SKIP_COPY.sub(b'skipCopy="0"', content)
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
