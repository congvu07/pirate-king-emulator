from pathlib import Path

import pytest

from pirate_king_server.persistence.mysql_frm import read_frm_tables

FRM_DIR = Path(__file__).resolve().parents[1] / "work/rootfs/home/pirate/programs/mysql/var/pirate20002"
pytestmark = pytest.mark.skipif(not FRM_DIR.is_dir(), reason="extracted MySQL files not present")


def test_reads_tables_missing_from_scripts() -> None:
    tables = read_frm_tables(FRM_DIR)
    ride = tables["t_user_ride"]
    assert [c.name for c in ride.columns] == ["uid", "cur_ride", "is_show", "receiveCellectReward", "va_ridids"]
    assert ride.primary is not None and ride.primary.columns == ["uid"]
    assert {c.name: c.default for c in ride.columns}["is_show"] == "1"
    assert [c.affinity for c in ride.columns] == ["INTEGER"] * 4 + ["BLOB"]
    # The soul script predates these columns.
    assert {"green", "level"} <= {c.name for c in tables["t_soul"].columns}


def test_keys_and_shards() -> None:
    tables = read_frm_tables(FRM_DIR)
    user = {k.name: k for k in tables["t_user"].keys}
    assert user["uname"].unique and user["pid"].unique and not user["prestige_num"].unique
    assert [k.columns for k in tables["t_mail"].keys if k.name != "PRIMARY"] == [
        ["reciever_uid", "mail_type", "recv_time"], ["recv_time"],
    ]
    assert "t_bag_0" not in tables and "t_bag" in tables
    assert "t_battle_record" in tables and "t_battle_record_1" not in tables
    assert any("AUTOINCREMENT" in s for s in tables["t_random_name"].create_sql())
