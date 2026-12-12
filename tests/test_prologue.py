"""A new character plays the prologue ("Start of the adventure", quests 15 to 32) through the server, as the
client's tutorial leads it: talk to Captain Jack, Whitebeard and Ace, fight the Marines on the burning warship
(campaign copy 1), recruit a teammate in the tavern, put it in the formation, and reach aide Angelika."""

from __future__ import annotations

from typing import Any

from conftest import GAME_ROOT
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.content import legacy_stats
from pirate_king_server.modules import copy, hero, task
from pirate_king_server.rpc import Session
from pirate_king_server.world import World

#: (quest, what it asks), in the order the quests come.
PROLOGUE = [
    (15, "talk"), (16, "talk"), (26, "talk"),
    (17, ("army", 18)), (19, ("army", 21)), (21, ("army", 24)),
    (25, "talk"), (22, "recruit"), (1004, "formation"), (31, "talk"),
    (23, ("army", 28)), (24, ("army", 32)), (32, "talk"),
]


#: One of the four heroes every new character finds in the tavern (``user.INIT_ALL_HERO``).
TAVERN_HERO = 10024


async def _fight(s: Session, world: World, army_id: int) -> None:
    """Beat ``army_id`` and every army before it in copy 1 that is not beaten yet."""
    uid = s.uid
    assert uid is not None
    chain: list[int] = []
    current = army_id
    while current and not copy.is_enemy_defeated(world, uid, current):
        chain.insert(0, current)
        before = world.table("ARMY")[current]["con_enemies"]
        current = int(before.get(0) or 0) if isinstance(before, dict) else 0
    master = hero.master_row(world, uid)
    for army in chain:
        for _ in range(5):  # a lost fight is simply tried again, as a player would
            world.database.update("t_user", {"fight_cdtime": 0}, [("uid", "=", uid)])  # skip the 3 s cooldown
            data = world.table("ARMY")[army]
            if int(data["army_type"]) == copy.ARMY_TYPE_NPC:
                team = int(data["npc_formation_id"])
                fmt = world.table("TEAM")[team]["fmt"]
                slots = [master["hid"] if int(fmt.get(i, 0)) == 1 else 0 for i in range(9)]
                result: Any = await call(s, "copy.attack", 1, army, team, slots)
            else:
                result = await call(s, "copy.attack", 1, army)
            assert isinstance(result, dict), (army, result)
            if result["appraisal"] <= 7:
                break
        assert result["appraisal"] <= 7, f"lost to army {army} five times"


async def test_prologue(world: World) -> None:
    s = await _character(world, 7301)
    uid = s.uid
    assert uid is not None

    for quest, goal in PROLOGUE:
        book = task.QuestBook(world, uid)
        if quest not in book.accept:
            taken = await call(s, "task.accept", quest)
            assert taken["ret"] == "ok", (quest, taken)
        if isinstance(goal, tuple):
            await _fight(s, world, goal[1])
        elif goal == "recruit":
            pub = await call(s, "hero.getPubHeroes")
            assert 10022 in {h["htid"] for h in pub}  # dropped by the Marine squad (army 24) in quest 21
            await call(s, "hero.recruit", 10022)
            # The 2022 creature stats (the server's default) make the prologue's Marines too strong for the main
            # character and 10022: a player takes one of the starting tavern heroes, built for them.
            await call(s, "hero.recruit", TAVERN_HERO)
        elif goal == "formation":
            formation = await call(s, "formation.getAllFormation")
            fid = next(iter(formation["info"]))
            row = formation["info"][fid]
            slots = [int(row[f"hid{i}"]) for i in range(1, 10)]
            mate = next(int(h["hid"]) for h in hero.recruited(world, uid).values() if int(h["htid"]) == TAVERN_HERO)
            slots[1] = mate  # the slot opened second at level 1
            assert await call(s, "formation.setCurFormation", fid, slots) == "ok"
        done = await call(s, "task.complete", quest)
        assert done["ret"] == "ok", (quest, goal, done)

    quests = await call(s, "task.getAllTask")
    complete = {q["taskId"] for q in quests["complete"]}
    assert {q for q, _ in PROLOGUE} <= complete
    # Chapter 1 starts: "New captain" (11001), from aide Angelika.
    assert 11001 in {q["taskId"] for q in quests["canAccept"]} | {q["taskId"] for q in quests["accept"]}
    assert len(hero.recruited(world, uid)) == 3


def test_creature_stats(world: World) -> None:
    """The server uses the 2022 creature stats, but monsters' base hp from 2013 where 2022 raised it (the prologue
    Marine 1000112: 185, not 50,000); every 2013 stat only with ``PK_LEGACY_STATS=1`` (docs/progress.md)."""
    creatures = world.table("CREATURES")
    assert creatures[1000112][24] == 185
    data = GAME_ROOT / "rpcfw" / "data"
    old = legacy_stats.load(data / "btscache" / "CREATURES.php")
    assert int(old[1000112][24]) == 185


def test_drop_tables_use_the_btstore_keys(world: World) -> None:
    """``DropDef``: the counts sit under ``drop_list_type_num_list`` / ``drop_list_type_num``."""
    from pirate_king_server.modules import bag, item

    (item_id,) = bag.drop_items(world, 200001)  # one item 11001
    row = item.get(world, item_id)
    assert row is not None and row["item_template_id"] == 11001
