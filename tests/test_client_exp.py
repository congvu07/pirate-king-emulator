"""The main characters' experience table taken from the client (``content/client_exp.py``)."""

from __future__ import annotations

import zipfile
from pathlib import Path

from pirate_king_server.content import client_exp


def _client(tmp_path: Path, xml: str) -> Path:
    package = tmp_path / client_exp.PACKAGE
    package.parent.mkdir(parents=True)
    with zipfile.ZipFile(package, "w") as z:
        z.writestr(client_exp.FILE, xml)
    return tmp_path


def test_table_two_follows_the_client(tmp_path: Path) -> None:
    root = _client(tmp_path, '<root>\n  <level_up_exp id="1" name="Anh hùng" lv_2="1050" lv_3="2800"/>\n'
                             '  <level_up_exp id="2" name="x" lv_2="500" lv_30="117350" lv_31=""/>\n</root>')
    assert client_exp.load(root) == {1: {2: 1050, 3: 2800}, 2: {2: 500, 30: 117350}}
    exp_tbl = {1: {2: 1, 3: 2}, 2: {2: 1050, 30: 169000, 31: 199700}}
    client_exp.patcher(root)["EXP_TBL"](exp_tbl)
    assert exp_tbl == {1: {2: 1, 3: 2}, 2: {2: 500, 30: 117350, 31: 199700}}  # only table 2; blanks kept


def test_no_client_package(tmp_path: Path) -> None:
    exp_tbl = {2: {30: 169000}}
    client_exp.patcher(tmp_path)["EXP_TBL"](exp_tbl)
    assert exp_tbl == {2: {30: 169000}}
