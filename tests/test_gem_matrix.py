"""The gem board (``modules/gem_matrix.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import gem_matrix, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def _board(rows: list[str]) -> dict[str, int]:
    """Rows of 8 cells: ``B`` a bomb, a digit a gem."""
    return {f"{x},{y}": gem_matrix.BOMB if c == "B" else int(c) for y, row in enumerate(rows) for x, c in enumerate(row)}


def test_cleared_squares_and_bombs() -> None:
    board = _board(["11111111", "11111111", "111B1111", "11111111",
                    "1111B111", "11111111", "11111111", "11111111"])
    assert sorted(gem_matrix._cleared(board, 3, "0,0")) == sorted(f"{x},{y}" for x in range(2) for y in range(2))
    cleared = gem_matrix._cleared(board, 3, "2,1")  # catches the bomb at 3,2, whose square reaches 4,3
    assert "4,3" in cleared and "4,5" not in cleared
    chain = gem_matrix._cleared(board, 3, "3,3")  # both bombs: up to 5,5
    assert "5,5" in chain and "6,6" not in chain


def test_collapse() -> None:
    board = _board(["12345671", "23456712", "34567123", "45671234",
                    "56712345", "67123456", "71234567", "12345671"])
    info = {"level": 1, "todaybomb": gem_matrix.BOMBS_A_DAY}  # no new bombs
    new = gem_matrix._collapse(info, board, ["0,6", "0,7"])
    assert [new[f"0,{y}"] for y in range(2, 8)] == [board[f"0,{y}"] for y in range(0, 6)]
    assert all(1 <= new[f"0,{y}"] <= 21 for y in range(2))
    assert all(new[f"1,{y}"] == board[f"1,{y}"] for y in range(8))


async def test_play(world: World) -> None:
    s = await _character(world, 9931)
    uid = s.uid or 0
    with pytest.raises(RpcError):
        await call(s, "gemmatrix.getInfo")
    switch.open_switches(world, uid, [gem_matrix.SWITCH_GEM_MATRIX])
    info = await call(s, "gemmatrix.getInfo")
    assert info["id"] == 1 and info["count"] == 10 and len(info["matrix"]) == 64
    assert await call(s, "gemmatrix.getScore") == {"score": 0, "elite": 0}
    world.database.update(user.TABLE, {"belly_num": 10000, "gold_num": 0}, [("uid", "=", uid)])
    got = await call(s, "gemmatrix.explode", 3, "4,4")
    assert got["score"] > 0 and len(got["newmatrix"]) == 64
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) == 0
    assert await call(s, "gemmatrix.explode", 5, "4,4") == "err"  # 30 gold
    with pytest.raises(RpcError):
        await call(s, "gemmatrix.explode", 1, "4,4")
    gem_matrix.add_score_elite(world, uid, elite=5)
    assert (await call(s, "gemmatrix.getScore"))["elite"] == got["elite"] + 5
    up = await call(s, "gemmatrix.levelUp")
    assert up["id"] == 2 and all(v == gem_matrix.BOMB or v > 100 for v in up["newmatrix"].values())
    assert gem_matrix.get_info(world, uid)["va_info"]["matrix"] == up["newmatrix"]
    with pytest.raises(RpcError):
        await call(s, "gemmatrix.levelUp")
