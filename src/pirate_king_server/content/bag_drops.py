"""🧪 Contents for the random gift bags whose drop table exists nowhere (invented, at the user's request).

148 of the 184 random gift bags (item type 5) name a ``use_drop_template_id`` that is in neither the 2022 nor the
2013 ``DROPITEM``; rpcfw failed them as well. Several unrelated bags even share one missing id (260010: a mooncake,
a 7-star gem bag, a level-110 treasure bag), so each bag gets its own table here, chosen from the bag's name in the
client (``itemconfig.xml``; Vietnamese in brackets below). A bag gives one item, picked at random with equal weight
from a pool built from the server's item table when first used, so everything given is an item the server knows:

* devil fruit bags and chests (Túi Trái ác quỷ a~b sao, Hòm / Kho báu ác ma ...): a fruit (type 6) of quality
  a..b; the chests by tier (common 1-3 ... legendary 6-7, mysterious 7); month / festival fruit bags 5-6;
* treasure bags (Túi báu vật tím / cam / đỏ <level> A/B, named sets): a treasure (type 17) of that colour
  (purple 6, orange 7, red 5) and hero level; A is the first half of the slots, B the second; a named set (Akainu,
  Blackbeard, Shanks, Jozu, Shirahoshi, Jinbe, Tiger, Shiki, Heavenly Yaksha, Caesar, Dial) only its own pieces;
* gem bags (Túi b.thạch random [n sao]): a gem (type 2) of that quality; the weapon bag a weapon (gear type 1);
* secondary pet bags (Túi Pet phụ random n sao): a co-pet egg (type 11, ``petEggType`` 0) of quality n;
* accessory bags (Túi trang sức ...): one of that accessory family (77007-77048); blueprint bags a fruit blueprint;
  the spirit stone bag a spirit stone; mineral bags the existing mineral drop (250005); the fashion and mount bags
  a fashion item (type 16) / mount (type 18);
* festival and event bags (month bags, mooncakes, fireworks, red envelopes, lucky coins, roses, chocolate, drums,
  rice cakes, golden event bags, Wanted bag): gold, in three tiers by the bag's size (the gold items 70701-70704,
  weighted as the existing gold envelopes 260008 / 260009).
"""

from __future__ import annotations

from typing import Any

#: bag item -> rule. ("fruit", lo, hi) | ("treasure", quality, level, half, set digit) | ("gem", lo, hi)
#: | ("arm", arm type, lo, hi) | ("copet", quality) | ("type", item type, lo, hi) | ("items", ids, count)
#: | ("drop", existing drop id) | ("gold", tier)
_LULY, _STATUE, _BELL, _GRAIL = range(77007, 77013), range(77013, 77019), range(77025, 77031), range(77043, 77049)
RULES: dict[int, tuple[Any, ...]] = {
    60001: ("arm", 1, 3, 5), 60002: ("gem", 1, 3), 60003: ("gem", 4, 4),
    **{i: ("gold", 2) for i in range(60034, 60042)},  # activity bags, months 5-12
    60043: ("fruit", 1, 3), 60044: ("fruit", 2, 4), 60045: ("fruit", 3, 5), 60046: ("fruit", 4, 6),
    60047: ("fruit", 5, 6),
    60048: ("fruit", 1, 3), 60049: ("fruit", 2, 4), 60050: ("fruit", 3, 5), 60051: ("fruit", 4, 6),
    60052: ("fruit", 5, 6), 60053: ("fruit", 6, 7), 60054: ("fruit", 7, 7),
    60055: ("treasure", 6, 80, "B", None), 60056: ("treasure", 6, 90, "B", None),
    60057: ("treasure", 6, 100, "B", None),
    60058: ("treasure", 7, 90, "A", None), 60059: ("treasure", 7, 90, "B", None),
    60060: ("treasure", 7, 100, "A", None), 60061: ("treasure", 7, 100, "B", None),
    60062: ("fruit", 5, 6),
    60063: ("gold", 1), 60064: ("gold", 1), 60065: ("gold", 2), 60066: ("gold", 2), 60067: ("gold", 3),
    60068: ("gold", 3),
    60069: ("treasure", 6, 110, "A", None), 60070: ("treasure", 6, 110, "B", None),
    60071: ("treasure", 7, 110, "A", None), 60072: ("treasure", 7, 110, "B", None),
    60073: ("treasure", 7, 120, "A", None), 60074: ("treasure", 7, 120, "B", None),
    60075: ("treasure", 7, 130, "A", None), 60076: ("treasure", 7, 130, "B", None),
    60077: ("fruit", 5, 6), 60078: ("gold", 2),
    60079: ("treasure", 6, 120, "A", None), 60080: ("treasure", 6, 120, "B", None),
    60081: ("gold", 1), 60082: ("gold", 2), 60083: ("gold", 3),
    60085: ("treasure", 7, 130, "A", None), 60086: ("treasure", 7, 130, "B", None),
    60087: ("copet", 6), 60088: ("copet", 5), 60089: ("copet", 4), 60090: ("copet", 3),
    60091: ("treasure", 5, 80, "A", None), 60092: ("treasure", 5, 80, "B", None),
    60095: ("treasure", 7, 140, "A", None), 60096: ("treasure", 7, 140, "B", None),
    60097: ("treasure", 6, 130, "A", None), 60098: ("treasure", 6, 130, "B", None),
    60099: ("fruit", 5, 6), 60100: ("fruit", 6, 7),
    60101: ("treasure", 7, 140, None, 2), 60102: ("treasure", 7, 140, None, 3),  # Blackbeard, Shanks
    60103: ("treasure", 7, 140, "A", 1), 60104: ("treasure", 7, 140, "B", 1),  # Akainu
    60105: ("fruit", 6, 7), 60106: ("gold", 2),
    60107: ("treasure", 7, 140, "A", 3), 60108: ("treasure", 7, 140, "B", 3),  # Shanks
    60109: ("treasure", 7, 140, "A", 2), 60110: ("treasure", 7, 140, "B", 2),  # Blackbeard
    60111: ("items", tuple(_LULY), 1), 60112: ("items", tuple(_STATUE), 1),
    60113: ("items", tuple(range(77001, 77061)), 1), 60114: ("gold", 2), 60115: ("fruit", 5, 6),
    60116: ("items", tuple(_GRAIL), 1), 60117: ("gold", 2),
    60118: ("fruit", 5, 5), 60119: ("fruit", 6, 6), 60120: ("fruit", 7, 7),  # immunity fruit bags
    60121: ("fruit", 5, 5), 60122: ("fruit", 6, 6), 60123: ("fruit", 7, 7),
    60124: ("blueprint", 6), 60125: ("blueprint", 7),
    60126: ("treasure", 7, 140, "A", 4), 60127: ("treasure", 7, 140, "B", 4),  # Jozu
    60128: ("treasure", 7, 140, "A", 0), 60129: ("treasure", 7, 140, "B", 0),
    60130: ("items", tuple(range(77001, 77061)), 1), 60132: ("fruit", 5, 6),
    60133: ("gold", 1), 60134: ("gold", 2), 60135: ("gold", 3),
    60136: ("gold", 1), 60137: ("gold", 2), 60138: ("gold", 3),
    60139: ("fruit", 6, 6), 60140: ("fruit", 7, 7),  # immunity bags A / B
    60141: ("items", tuple(_BELL), 1), 60142: ("fruit", 5, 6), 60144: ("gold", 1), 60145: ("gold", 1),
    60146: ("drop", 250005), 60147: ("items", (120102, 120202, 120302, 120402, 120502), 3),
    60149: ("spirit",), 60150: ("fruit", 5, 6),
    60151: ("treasure", 7, 150, "A", 2), 60152: ("treasure", 7, 150, "B", 2),  # Jinbe
    60153: ("treasure", 7, 150, "A", 3), 60154: ("treasure", 7, 150, "B", 3),  # Tiger
    60155: ("gold", 2), 60156: ("drop", 250005), 60157: ("type", 16, 6, 7), 60158: ("type", 18, 6, 8),
    60159: ("gold", 1), 60160: ("gold", 1), 60161: ("gem", 7, 7), 60162: ("gem", 8, 8),
    60163: ("gold", 1), 60164: ("gold", 2), 60165: ("gold", 3),
    60166: ("gold", 1), 60167: ("gold", 2), 60168: ("gold", 3),
    60169: ("treasure", 7, 150, "A", 1), 60170: ("treasure", 7, 150, "B", 1),  # Shirahoshi
    60171: ("treasure", 7, 160, "A", 2), 60172: ("treasure", 7, 160, "B", 2),  # Heavenly Yaksha
    60173: ("treasure", 7, 160, "A", 3), 60174: ("treasure", 7, 160, "B", 3),  # Caesar
    60175: ("treasure", 7, 110, None, None), 60176: ("treasure", 7, 120, None, None),
    60177: ("treasure", 7, 130, None, 1),  # Dial
    60178: ("treasure", 7, 140, None, 2), 60179: ("treasure", 7, 150, None, 1), 60180: ("treasure", 7, 150, None, 2),
    60181: ("treasure", 7, 150, None, 3), 60183: ("treasure", 7, 160, None, 2),
    60184: ("gold", 2), 60185: ("gold", 1), 60186: ("gold", 1),
}

#: gold items (20, 50, 100, 200 gold) and their weights by tier: tier 1 as drop 260009, tier 2 as 260008.
_GOLD = (70701, 70702, 70703, 70704)
_GOLD_WEIGHTS = {1: (90000, 5000, 5000, 0), 2: (50000, 30000, 15000, 5000), 3: (0, 40000, 40000, 20000)}


def _kind(row: Any) -> int:
    return int(row.get("type") or 0)


def _pool(items: Any, rule: tuple[Any, ...]) -> list[tuple[int, int]]:
    """(item, weight) pairs for ``rule`` from the server's ``ITEMS``."""
    kind = rule[0]

    def where(test: Any) -> list[tuple[int, int]]:
        return [(int(k), 10000) for k, row in sorted(items.items()) if test(int(k), row)]

    if kind == "fruit":
        return where(lambda k, r: _kind(r) == 6 and rule[1] <= int(r["item_quality"]) <= rule[2])
    if kind == "gem":
        return where(lambda k, r: _kind(r) == 2 and rule[1] <= int(r["item_quality"]) <= rule[2])
    if kind == "arm":
        return where(lambda k, r: _kind(r) == 1 and int(r.get("arm_type") or 0) == rule[1]
                     and rule[2] <= int(r["item_quality"]) <= rule[3])
    if kind == "copet":
        return where(lambda k, r: _kind(r) == 11 and int(r.get("petEggType") or 0) == 0
                     and int(r["item_quality"]) == rule[1])
    if kind == "type":
        return where(lambda k, r: _kind(r) == rule[1] and rule[2] <= int(r["item_quality"]) <= rule[3])
    if kind == "blueprint":  # fruit blueprints: the 1200xx-1280xx range of type 12
        return where(lambda k, r: _kind(r) == 12 and 120049 <= k <= 128000 and int(r["item_quality"]) == rule[1])
    if kind == "spirit":  # spirit stones of quality 3-6 (70501-70529)
        return where(lambda k, r: 70501 <= k <= 70529)
    if kind == "items":
        return [(int(i), 10000) for i in rule[1] if int(i) in items]
    if kind == "gold":
        return [(i, w) for i, w in zip(_GOLD, _GOLD_WEIGHTS[rule[1]], strict=True) if w and i in items]
    if kind == "treasure":
        _, quality, level, half, set_digit = rule
        found = where(lambda k, r: _kind(r) == 17 and int(r["item_quality"]) == quality
                      and int(r.get("hero_level") or 0) == level
                      and (set_digit is None or k // 100 % 10 == set_digit))
        if half is not None:
            slots = sorted({k // 10000 % 10 for k, _ in found})
            keep = set(slots[:len(slots) // 2] if half == "A" else slots[len(slots) // 2:])
            found = [(k, w) for k, w in found if k // 10000 % 10 in keep] or found
        return found
    return []


def table(world: Any, template_id: int) -> dict[str, Any] | None:
    """The invented drop table (``DROPITEM`` layout) of bag ``template_id``; ``None`` if it has no rule."""
    cache: dict[int, dict[str, Any] | None] = world.__dict__.setdefault("_bag_drops", {})
    if template_id in cache:
        return cache[template_id]
    rule = RULES.get(template_id)
    result: dict[str, Any] | None = None
    if rule is not None:
        if rule[0] == "drop":
            result = world.table("DROPITEM").get(rule[1])
        else:
            count = int(rule[2]) if rule[0] == "items" else 1
            pool = _pool(world.table("ITEMS"), rule)
            if pool:
                result = {"drop_id": 0, "drop_list_type_num_list": {1: {"drop_list_type_num": 1, "weight": 10000}},
                          "drop_list_num": len(pool),
                          "drop_list": {n: {"item_template_id": i, "weight": w, "item_num": count}
                                        for n, (i, w) in enumerate(pool)}}
    cache[template_id] = result
    return result
