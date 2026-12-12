"""The GM tool (``www/_admincp_v4`` of the original): changes a character's resources from the website.

The original was a PHP page that wrote straight into the game's database (and so had to be used "only while the
server is in maintenance"); every button added a fixed amount from ``config/config.json`` to the character of the
game account typed in. Here it runs inside the game server, so it changes the same rows the game reads and the
character may be online; the client sees a change of gold, belly and the like at once, everything else after the
window is opened again or the next login.

Layout as the original: the "server is running" note, the game account box, then the buttons in its rows. Ported:
every button the original showed (its advanced ones, a database console, server-wide mail, a server control page
and translation tools, were commented out there and are not ported). Item and hero lists come from the client's
own ``itemconfig.xml`` / ``heroes.xml`` (the original shipped copies of them).

🧪 Not in the original:
* A password protects the whole tool (the original asked one, the fixed ``admin`` / ``123456``, only for its
  advanced buttons; anyone could use the rest). It is set the first time the tool is opened, from this machine only;
  it is stored as a salted PBKDF2 hash in ``t_web_admin``.
* The amount box: empty means the original's fixed amount; any number replaces it. Totals stop at 2,000,000,000
  (the client keeps them in 32-bit numbers).
* The account box also takes a character name.
* "Main hero +1 level" really adds one level (the original wrote the experience of 100 more levels into
  ``all_exp`` and left ``level`` alone); the amount box gives the number of levels.
* "Add balance" adds to the website account's balance, spent on the Exchange page.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import logging
import secrets
import time
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ...rpc import RpcError
from ...world import World
from ..xml_package import PACKAGE, clean_items, repair_xml

log = logging.getLogger(__name__)

ADMIN_TABLE = "t_web_admin"
COOKIE = "pk_gm"
ITERATIONS = 200_000
#: 🧪 the most any total may reach through the tool
CAP = 2_000_000_000
LOCAL_PEERS = ("127.0.0.1", "::1", "localhost")
#: the main characters' templates (``getMainHero``)
MASTER_HTIDS = (11001, 11002, 11003, 11004, 11005, 11006)
#: ``config.json`` ``maxItemInMail`` / ``reward.MAIL_GIFT_ITEM``: the mail the items arrive in
MAIL_TEMPLATE = 1101
ANCIENT_DIAMOND = 120015
ALL_BLUE_MATERIALS = [
    [120101, 120102, 120103, 120104, 120105], [120201, 120202, 120203, 120204, 120205],
    [120301, 120302, 120303, 120304, 120305], [120401, 120402, 120403, 120404, 120405],
    [120501, 120502, 120503, 120504, 120505], [121101, 121102, 121103, 121104, 121105],
    [121201, 121202, 121203, 121204, 121205], [121301, 121302, 121303, 121304, 121305],
    [121401, 121402, 121403, 121404, 121405], [121451, 121452]]
GEMS_LEVEL_8 = [[40071, 40072, 40073, 40074, 40075], [40076, 40077]]
#: ``showUpdateInformation`` filters, by the server's item class (``ItemDef::ITEM_*``, ``ITEMS.type``); 🧪 the
#: equipment, gem, gift and miscellaneous lists are new. "Misc" holds every item no other list shows.
ITEM_LISTS: dict[str, tuple[str, frozenset[int] | None]] = {
    "all": ("All", None),
    "equip": ("Equipment", frozenset({1, 10, 17})),  # gear, ship parts, accessories
    "gem": ("Gems", frozenset({2})),
    "gift": ("Gifts", frozenset({4, 5})),  # gift packs and random gift packs
    "fruit": ("Devil fruits", frozenset({6})),
    "egg": ("Pet eggs", frozenset({11})),
    "dress": ("Fashion", frozenset({16, 22})),
    "mount": ("Mounts", frozenset({18})),
    "misc": ("Misc", frozenset()),
}
_LISTED_TYPES = frozenset().union(*(types for _, types in ITEM_LISTS.values() if types))
HERO_PICTURES = "/T9NuoYa/assets/bitmaps/heroHeads/"
ITEM_PICTURES = "/T9NuoYa/assets/bitmaps/"
PICTURE_SUFFIXES = (".png", ".jpg", ".gif")
PICTURE_MAGIC = (bytes([0x89]) + b"PNG", bytes([0xFF, 0xD8]), b"GIF8")  # what a browser can show
#: ``resetElement``, ``resetGetHaki``
ELEMENT_RESET = {"playtimes": 3, "movetimes": 15, "refreshtimes": 5}
HAKI_RESET = {"bellyTimes": 255, "goldTimes": 0}


class Refused(Exception):
    """A message for the GM instead of a change."""


@dataclass(frozen=True)
class Target:
    uid: int
    uname: str
    account: int
    account_name: str


@dataclass(frozen=True)
class Action:
    key: str
    label: str
    #: the original's fixed amount (0: none)
    default: int
    run: Callable[[GmTool, Target, int], str]
    width: int = 25


def _hash(secret: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, ITERATIONS).hex()


class GmTool:
    def __init__(self, world: World, client_root: Path | None = None) -> None:
        self.world = world
        self.client_root = client_root
        self.sessions: set[str] = set()
        self._items: list[dict[str, str]] | None = None
        self._heroes: list[dict[str, str]] | None = None
        world.database.conn.execute(
            f"CREATE TABLE IF NOT EXISTS {ADMIN_TABLE} (id INTEGER PRIMARY KEY, salt TEXT NOT NULL, "
            "password TEXT NOT NULL)")

    # -- password ------------------------------------------------------------------------------------------------
    def has_password(self) -> bool:
        return self.world.database.conn.execute(f"SELECT 1 FROM {ADMIN_TABLE} WHERE id = 1").fetchone() is not None

    def set_password(self, password: str) -> None:
        salt = secrets.token_bytes(16)
        self.world.database.conn.execute(f"DELETE FROM {ADMIN_TABLE} WHERE id = 1")
        self.world.database.conn.execute(f"INSERT INTO {ADMIN_TABLE} (id, salt, password) VALUES (1, ?, ?)",
                                         (salt.hex(), _hash(password, salt)))

    def check_password(self, password: str) -> bool:
        row = self.world.database.conn.execute(f"SELECT salt, password FROM {ADMIN_TABLE} WHERE id = 1").fetchone()
        if row is None or len(password) > 64:
            return False
        return hmac.compare_digest(_hash(password, bytes.fromhex(row["salt"])), row["password"])

    def logged_in(self, headers: dict[str, str]) -> bool:
        for part in headers.get("cookie", "").split(";"):
            key, _, value = part.strip().partition("=")
            if key == COOKIE and value in self.sessions:
                return True
        return False

    def log_in(self) -> str:
        token = secrets.token_urlsafe(32)
        self.sessions.add(token)
        return token

    def log_out(self, headers: dict[str, str]) -> None:
        for part in headers.get("cookie", "").split(";"):
            key, _, value = part.strip().partition("=")
            if key == COOKIE:
                self.sessions.discard(value)

    # -- the character -------------------------------------------------------------------------------------------
    def find(self, name: str) -> Target:
        """``isLogin``: the character of the website account ``name``, or the character named ``name``."""
        name = name.strip()
        if not name:
            raise Refused("Please enter the game account name.")
        db = self.world.database.conn
        account = db.execute("SELECT id, name FROM t_web_account WHERE name = ?", (name,)).fetchone()
        if account is not None:
            row = db.execute("SELECT uid, uname, pid FROM t_user WHERE pid = ? AND status != 0 ORDER BY uid LIMIT 1",
                             (int(account["id"]),)).fetchone()
            if row is None:
                raise Refused("This account exists but has no character yet. Log in to the game to create one.")
        else:
            row = db.execute("SELECT uid, uname, pid FROM t_user WHERE uname = ? AND status != 0 LIMIT 1",
                             (name,)).fetchone()
            if row is None:
                raise Refused("No game account or character has this name.")
            account = db.execute("SELECT id, name FROM t_web_account WHERE id = ?", (int(row["pid"]),)).fetchone()
        return Target(int(row["uid"]), str(row["uname"]), int(row["pid"]),
                      str(account["name"]) if account is not None else "")

    # -- helpers -------------------------------------------------------------------------------------------------
    def _push_user(self, uid: int, fields: list[str]) -> None:
        """Show the new ``t_user`` values in the client of an online character (``re.user.updateUser``)."""
        from ...modules import city, user

        session = self.world.session_of(uid)
        if session is not None:
            values = user.get_fields(self.world, uid, fields)
            city._send(session, session, "re.user.updateUser", {k: int(v) for k, v in values.items()})

    def _add_user(self, target: Target, column: str, amount: int) -> None:
        from ...modules import user

        if column in user.RESOURCE_MAX:
            user.add_resource(self.world, target.uid, column, amount)
        else:
            old = int(user.get_fields(self.world, target.uid, [column])[column])
            self.world.database.update(user.TABLE, {column: min(old + amount, max(CAP, old))},
                                       [("uid", "=", target.uid)])
        self._push_user(target.uid, [column])

    def _add_column(self, table: str, column: str, uid: int, amount: int, missing: str) -> None:
        row = self.world.database.select_one(table, [column], [("uid", "=", uid)])
        if row is None:
            raise Refused(missing)
        old = int(row[column])
        self.world.database.update(table, {column: min(old + amount, max(CAP, old))}, [("uid", "=", uid)])

    def _row(self, table: str, fields: list[str], uid: int, missing: str) -> dict[str, Any]:
        row = self.world.database.select_one(table, fields, [("uid", "=", uid)])
        if row is None:
            raise Refused(missing)
        return row

    def send_items(self, uid: int, templates: dict[int, int]) -> int:
        """``MailLogic::sendSysItemMailByTemplate``: new items, by mail (five to a mail). Returns how many mails."""
        from ...modules import item, mail

        items = self.world.table("ITEMS")
        ids: list[int] = []
        for template_id, num in templates.items():
            if template_id in items and num > 0:
                ids += item.add(self.world, template_id, num, uid)
        if not ids:
            raise Refused("None of these items exist on this server.")
        for start in range(0, len(ids), mail.MAX_ITEMS):
            chunk = ids[start:start + mail.MAX_ITEMS]
            data: list[Any] = [""]
            for item_id in chunk:
                row = item.get(self.world, item_id)
                if row is not None:
                    data.append({"item_template_id": int(row["item_template_id"]),
                                 "item_number": int(row["item_num"])})
            mail.send_items(self.world, uid, chunk, MAIL_TEMPLATE, data)
        return (len(ids) + mail.MAX_ITEMS - 1) // mail.MAX_ITEMS

    def _stack(self, template_id: int) -> int:
        from ...modules import item

        return max(1, item.stackable(self.world, template_id))

    def master(self, uid: int) -> dict[str, Any]:
        from ...modules import hero

        return hero.master_row(self.world, uid)

    # -- the client's lists ------------------------------------------------------------------------------------
    def _table(self, name: str) -> ET.Element | None:
        if self.client_root is None:
            return None
        path = self.client_root / PACKAGE
        try:
            with zipfile.ZipFile(path) as package:
                data = repair_xml(package.read(name))
                return ET.fromstring(clean_items(data) if name == "itemconfig.xml" else data)
        except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError):
            log.warning("GM tool: no %s in %s", name, path)
            return None

    def items(self) -> list[dict[str, str]]:
        if self._items is None:
            root = self._table("itemconfig.xml")
            section = root.find("items") if root is not None else None
            known = self.world.table("ITEMS")
            self._items = [dict(e.attrib) for e in (section if section is not None else [])
                           if e.attrib.get("id", "").isdigit() and int(e.attrib["id"]) in known]
            for entry in self._items:
                row = known[int(entry["id"])]
                entry["type"] = str(int(row.get("type") or 0))
                entry["level"] = _use_level(row, entry)
            others = self._other_pictures()
            for entry in self._items:
                entry["picture"] = self._item_picture(entry, others)
        return self._items

    def _item_picture(self, entry: dict[str, str], others: dict[str, str]) -> str:
        """The item's own small icon (what the bag shows). The big picture only when that is missing: about 600
        items share one of a few stand-in big pictures (a bottle, a chest, a fruit). Then a picture of the same
        name elsewhere in ``bitmaps`` (boss and guide pictures); "" when the client has none."""
        names = [entry.get("itemSmall", ""), entry.get("itemBig", "")]
        for name in names:
            if name and self._has_picture(name):
                return name
        for name in names:
            if name and Path(name).stem.lower() in others:
                return others[Path(name).stem.lower()]
        return ""

    def _other_pictures(self) -> dict[str, str]:
        if self.client_root is None:
            return {}
        bitmaps = self.client_root / "assets" / "bitmaps"
        found: dict[str, str] = {}
        for file in sorted(bitmaps.rglob("*")):
            relative = file.relative_to(bitmaps).as_posix()
            if file.suffix.lower() in PICTURE_SUFFIXES and not relative.startswith("item"):
                found.setdefault(file.stem.lower(), relative)
        return found

    def _has_picture(self, name: str) -> bool:
        """The file is there and a browser can show it (one icon is really a TIFF file)."""
        if self.client_root is None:
            return False
        file = self.client_root / "assets" / "bitmaps" / name
        if not file.is_file():
            return False
        with file.open("rb") as stream:
            head = stream.read(4)
        return head.startswith(PICTURE_MAGIC)

    def heroes(self) -> list[dict[str, str]]:
        if self._heroes is None:
            root = self._table("heroes.xml")
            known = self.world.table("CREATURES")
            self._heroes = [dict(e.attrib) for e in (root if root is not None else [])
                            if e.attrib.get("htid", "").isdigit() and int(e.attrib["htid"]) in known]
        return self._heroes

    def detail(self, target: Target) -> list[tuple[str, str]]:
        """``ShowDetailAccount``"""
        db = self.world.database

        def get(table: str, fields: list[str]) -> dict[str, Any]:
            return db.select_one(table, fields, [("uid", "=", target.uid)]) or {}

        def n(value: Any) -> str:
            return f"{int(value or 0):,}"

        u = get("t_user", ["belly_num", "gold_num", "experience_num", "prestige_num", "vip", "gem_exp"])
        master = self.master(target.uid)
        names = {int(h["htid"]): h.get("name", "").strip() for h in self.heroes()}
        soul = get("t_soul", ["blue", "purple", "green"])
        jewelry = get("t_jewelry", ["element", "energy"])
        apple = get("t_apple_factory", ["demon_kernel", "apple_experience"])
        haki = dict(get("t_haki", ["va_hakiInfo"]).get("va_hakiInfo") or {})
        treasure = dict(get("t_treasure", ["va_treasure"]).get("va_treasure") or {})
        smelting = dict(dict(get("t_smelting", ["va_smelt_info"]).get("va_smelt_info") or {}).get("integral") or {})
        balance = db.conn.execute("SELECT balance FROM t_web_account WHERE id = ?", (target.account,)).fetchone()
        return [
            ("Game account", target.account_name or "-"), ("Character", target.uname),
            ("Main hero", names.get(int(master["htid"]), str(master["htid"]))), ("Level", str(master["level"])),
            ("Belly", n(u.get("belly_num"))), ("Gold", n(u.get("gold_num"))),
            ("Battle merit", n(u.get("experience_num"))), ("Prestige", n(u.get("prestige_num"))),
            ("VIP", str(u.get("vip", 0))), ("Gem EXP", n(u.get("gem_exp"))),
            ("Blue souls", n(soul.get("blue"))), ("Purple souls", n(soul.get("purple"))),
            ("Green souls", n(soul.get("green"))),
            ("Honour points", n(get("t_honourshop", ["honour_point"]).get("honour_point"))),
            ("Element points", n(get("t_element_sys", ["element_score"]).get("element_score"))),
            ("Carving stones", n(get("t_cruise", ["carved_stone"]).get("carved_stone"))),
            ("Sea soul stones", n(get("t_seasoul", ["seasoul_num"]).get("seasoul_num"))),
            ("Element stones", n(jewelry.get("element"))), ("Energy stones", n(jewelry.get("energy"))),
            ("Devil kernels", n(apple.get("demon_kernel"))), ("Devil fruit EXP", n(apple.get("apple_experience"))),
            ("Haki attack", n(haki.get("attack"))), ("Haki defence", n(haki.get("defense"))),
            ("Haki HP", n(haki.get("hp"))), ("Haki mastery", n(haki.get("master"))),
            ("Haki asura", n(haki.get("xiuluo"))),
            ("Star spirits", n(get("t_astrolabe_stone", ["stone_num"]).get("stone_num"))),
            ("Treasure hunt red stars", n(treasure.get("red_score"))),
            ("Treasure hunt purple stars", n(treasure.get("purple_score"))),
            ("Smelting red stars", n(smelting.get("red"))), ("Smelting purple stars", n(smelting.get("purple"))),
            ("Website balance", n(balance["balance"]) if balance is not None else "-"),
        ]


# -- the buttons (``DatabaseManager.php``) ----------------------------------------------------------------------
def _user_column(column: str, label: str) -> Callable[[GmTool, Target, int], str]:
    def run(gm: GmTool, t: Target, amount: int) -> str:
        gm._add_user(t, column, amount)
        return f"{label} {amount:,}."
    return run


def _column(table: str, column: str, label: str, missing: str) -> Callable[[GmTool, Target, int], str]:
    def run(gm: GmTool, t: Target, amount: int) -> str:
        gm._add_column(table, column, t.uid, amount, missing)
        return f"{label} {amount:,}."
    return run


def _shop_points(column: str) -> Callable[[GmTool, Target, int], str]:
    """🧪 Points of an exchange shop: nothing in single player earns them."""
    def run(gm: GmTool, t: Target, amount: int) -> str:
        from ...modules import exchange_shop

        exchange_shop.load(gm.world, t.uid)  # the row is made on first use
        gm._add_column(exchange_shop.TABLE, column, t.uid, amount, "No exchange shop data.")
        return f"{exchange_shop.POINTS[column]} {amount:,}."
    return run


def _vip(gm: GmTool, t: Target, amount: int) -> str:
    levels = [int(v["vip_lv"]) for v in gm.world.table("VIP").values()]
    vip = max(0, min(amount, max(levels)))
    gm.world.database.update("t_user", {"vip": vip}, [("uid", "=", t.uid)])
    gm._push_user(t.uid, ["vip"])
    return f"VIP set to {vip}."


def _carved_stone(gm: GmTool, t: Target, amount: int) -> str:
    gm._add_column("t_cruise", "carved_stone", t.uid, amount, "This character has not unlocked gem carving.")
    gm.world.database.update("t_cruise", {"free_dice_times": 5, "gold_dice_times": 35}, [("uid", "=", t.uid)])
    return f"Carving stones {amount:,} (and the dice throws refilled)."


def _ancient_diamonds(gm: GmTool, t: Target, amount: int) -> str:
    gm.send_items(t.uid, {ANCIENT_DIAMOND: gm._stack(ANCIENT_DIAMOND) * 5})
    return "Ancient diamonds sent to the mailbox. Check your mail!"


def _groups(groups: list[list[int]], message: str) -> Callable[[GmTool, Target, int], str]:
    def run(gm: GmTool, t: Target, amount: int) -> str:
        for group in groups:
            gm.send_items(t.uid, {tid: gm._stack(tid) for tid in group})
        return message
    return run


def _haki(gm: GmTool, t: Target, amount: int) -> str:
    """``HakiLogic::updateHakiInfo(uid, [0, n, n, n, n, n])``"""
    row = gm._row("t_haki", ["va_hakiInfo"], t.uid, "This character has not unlocked haki.")
    va = dict(row["va_hakiInfo"] or {})
    for key in ("attack", "defense", "hp", "master", "xiuluo"):
        va[key] = min(int(va.get(key) or 0) + amount, CAP)
    gm.world.database.update("t_haki", {"va_hakiInfo": va}, [("uid", "=", t.uid)])
    return f"Haki {amount:,}."


def _treasure_stars(gm: GmTool, t: Target, amount: int) -> str:
    row = gm._row("t_treasure", ["va_treasure"], t.uid, "This character has not unlocked treasure hunting.")
    va = dict(row["va_treasure"] or {})
    for key in ("red_score", "purple_score"):
        va[key] = min(int(va.get(key) or 0) + amount, CAP)
    gm.world.database.update("t_treasure", {"va_treasure": va}, [("uid", "=", t.uid)])
    return f"Treasure hunt stars {amount:,}."


def _smelting_stars(gm: GmTool, t: Target, amount: int) -> str:
    row = gm._row("t_smelting", ["va_smelt_info"], t.uid, "This character has not unlocked smelting.")
    va = dict(row["va_smelt_info"] or {})
    if "integral" not in va:  # the old layout: a plain list of artificers (smelting.load)
        va = {"integral": {"red": 0, "purple": 0}, "artificers": list(va.values())}
    integral = dict(va["integral"] or {})
    for key in ("red", "purple"):
        integral[key] = min(int(integral.get(key) or 0) + amount, CAP)
    va["integral"] = integral
    gm.world.database.update("t_smelting", {"va_smelt_info": va}, [("uid", "=", t.uid)])
    return f"Smelting stars {amount:,}."


def _astrolabe_level(gm: GmTool, t: Target, amount: int) -> str:
    """The main star chart to its last star: ``ast_lev`` = the last star's ``astExpId``, with all its experience."""
    gm._row("t_astrolabe_stone", ["stone_num"], t.uid, "This character has not unlocked the star chart.")
    trays = gm.world.table("ASTROLABE_TRAYMAIN")
    last_tray = trays[max(trays)]
    cons_id = int(last_tray[max(last_tray)])
    exp_id = int(gm.world.table("ASTROLABE_STARS")[cons_id]["astExpId"])
    steps = gm.world.table("ASTROLABE_EXP")
    all_exp = sum(int(exp) for i in range(1, exp_id + 1) for exp in dict(steps[i][1]))
    updated = gm.world.database.update("t_astrolabe_info", {"ast_lev": exp_id, "all_levlup_exp": all_exp},
                                       [("uid", "=", t.uid), ("ast_id", "=", 1)])
    if not updated:
        raise Refused("This character has not unlocked the star chart.")
    return f"Star chart raised to level {exp_id}."


def _rooms_and_research(gm: GmTool, t: Target, amount: int) -> str:
    """Every ship room and every research to the main hero's level."""
    level = int(gm.master(t.uid)["level"])
    db = gm.world.database
    boat = db.select_one("t_sailboat", ["va_boat_info"], [("uid", "=", t.uid)])
    if boat is not None:
        va = dict(boat["va_boat_info"] or {})
        va["cabin_id_lv"] = {k: {**dict(v), "level": level} for k, v in dict(va.get("cabin_id_lv") or {}).items()}
        db.update("t_sailboat", {"va_boat_info": va}, [("uid", "=", t.uid)])
    tech = db.select_one("t_sci_tech", ["va_st_info"], [("uid", "=", t.uid)])
    if tech is not None:
        va = dict(tech["va_st_info"] or {})
        va["st_id_lv"] = {k: {**dict(v), "lv": level} for k, v in dict(va.get("st_id_lv") or {}).items()}
        db.update("t_sci_tech", {"va_st_info": va}, [("uid", "=", t.uid)])
    return f"Ship rooms and research raised to level {level}."


def _reset(table: str, values: dict[str, int], label: str, missing: str) -> Callable[[GmTool, Target, int], str]:
    def run(gm: GmTool, t: Target, amount: int) -> str:
        if not gm.world.database.update(table, values, [("uid", "=", t.uid)]):
            raise Refused(missing)
        return label
    return run


def _reset_treasure(gm: GmTool, t: Target, amount: int) -> str:
    if not gm.world.database.update("t_treasure", {"hunt_aviable_num": amount, "gold_refresh_num": 0},
                                    [("uid", "=", t.uid)]):
        raise Refused("This character has not unlocked treasure hunting.")
    return f"Treasure hunts reset to {amount:,}."


def _master_levels(gm: GmTool, t: Target, amount: int) -> str:
    from ...modules import hero, user

    row = gm.master(t.uid)
    table = gm.world.table("EXP_TBL")[int(gm.world.table("CREATURES")[int(row["htid"])][hero.CREATURE_EXP_ID])]
    target = int(row["level"]) + max(1, amount)
    if int(row["level"]) + 1 not in table:
        raise Refused(f"The main hero is at the highest level ({row['level']}).")
    target = min(target, max(table))
    need = sum(int(table[lv]) for lv in range(int(row["level"]) + 1, target + 1)) - int(row["exp"])
    hero.add_exp(gm.world, row, max(need, 0), user.master_level(gm.world, t.uid))
    return f"Main hero raised to level {row['level']}. Log in again to see it."


def _crew_levels(gm: GmTool, t: Target, amount: int) -> str:
    """Every crewmate to the main hero's level, with ``rebirthNum`` ``floor((level - 45) / 5)``."""
    from ...modules import hero

    level = int(gm.master(t.uid)["level"])
    crew_level = min(level, hero.HERO_MAX_LEVEL)
    rebirth = max(0, (crew_level - 45) // 5)
    rows = gm.world.database.select(hero.HERO_TABLE, hero.HERO_FIELDS, [("uid", "=", t.uid)])
    count = 0
    for row in rows:
        if int(row["htid"]) in MASTER_HTIDS or hero.is_master_hero(int(row["htid"])):
            continue
        row["va_hero"] = dict(row["va_hero"] or {})
        row.update(level=crew_level, rebirthNum=rebirth, exp=0)
        row["curHp"] = hero.max_hp(gm.world, row)
        hero.save(gm.world, row)
        count += 1
    return f"{count} crewmates raised to level {crew_level} (rebirth {rebirth}). Log in again to see it."


def _balance(gm: GmTool, t: Target, amount: int) -> str:
    db = gm.world.database.conn
    row = db.execute("SELECT balance FROM t_web_account WHERE id = ?", (t.account,)).fetchone()
    if row is None:
        raise Refused("This character has no website account.")
    db.execute("UPDATE t_web_account SET balance = ? WHERE id = ?",
               (min(int(row["balance"]) + amount, 10 ** 15), t.account))
    return f"Website balance {amount:,}."


_NOT_HONOUR = "This character has not unlocked the battlefield shop."
_NOT_ELEMENT = "This character has not unlocked the element game."
_NOT_JEWELRY = "This character has not unlocked Impel Down."

#: The rows of buttons, as ``ShowAllFunction.php``.
ROWS: list[list[Action]] = [
    [Action("addBeri", "Add Belly", 1_000_000_000, _user_column("belly_num", "Belly")),
     Action("addGold", "Add Gold", 100_000_000, _user_column("gold_num", "Gold")),
     Action("addExperience", "Add Battle Merit", 100_000_000, _user_column("experience_num", "Battle merit")),
     Action("addPrestige", "Add Prestige", 100_000_000, _user_column("prestige_num", "Prestige"))],
    [Action("addSoulBlue", "Blue Souls", 100_000_000, _column("t_soul", "blue", "Blue souls", "No soul data.")),
     Action("addSoulPurple", "Purple Souls", 100_000_000,
            _column("t_soul", "purple", "Purple souls", "No soul data.")),
     Action("addSoulGreen", "Green Souls", 100_000_000,
            _column("t_soul", "green", "Green souls", "No soul data.")),
     Action("addHonourPoint", "Add Honour Points", 100_000_000,
            _column("t_honourshop", "honour_point", "Honour points", _NOT_HONOUR))],
    [Action("addVIP", "VIP", 12, _vip),
     Action("addElementScore", "Add Element Points", 100_000_000,
            _column("t_element_sys", "element_score", "Element points", _NOT_ELEMENT)),
     Action("addCarvedStone", "Add Carving Stones", 100_000_000, _carved_stone),
     Action("addSeaSoulNum", "Add Sea Soul Stones", 100_000_000,
            _column("t_seasoul", "seasoul_num", "Sea soul stones", "This character has not unlocked sea souls."))],
    [Action("addJewelryElement", "Add Element Stones", 100_000_000,
            _column("t_jewelry", "element", "Element stones", _NOT_JEWELRY)),
     Action("addJewelryEnergy", "Add Energy Stones", 100_000_000,
            _column("t_jewelry", "energy", "Energy stones", _NOT_JEWELRY)),
     Action("addAppleFactoryDemonKernel", "Add Devil Kernels", 100_000_000,
            _column("t_apple_factory", "demon_kernel", "Devil kernels", "No devil fruit factory yet.")),
     Action("addAppleFactoryAppleExperience", "Devil Fruit EXP", 100_000_000,
            _column("t_apple_factory", "apple_experience", "Devil fruit experience", "No devil fruit factory yet."))],
    [Action("addItemNumberGudaijingshi", "Send Ancient Diamonds", 0, _ancient_diamonds),
     Action("addItemNumberAllBlue", "Send All Blue Materials", 0,
            _groups(ALL_BLUE_MATERIALS, "All Blue materials sent to the mailbox. Check your mail!")),
     Action("addItemGemLv8", "Send 8-Star Gems", 0,
            _groups(GEMS_LEVEL_8, "A set of 8-star gems sent to the mailbox. Check your mail!")),
     Action("addNumberStarSmelting", "Add Smelting Stars", 100_000_000, _smelting_stars)],
    [Action("addHakiNumber", "Add Haki", 100_000_000, _haki),
     Action("addAstrolabeStoneNumber", "Add Star Spirits", 100_000_000,
            _column("t_astrolabe_stone", "stone_num", "Star spirits",
                    "This character has not unlocked the star chart.")),
     Action("addGemExp", "Add Gem EXP", 100_000_000, _user_column("gem_exp", "Gem experience")),
     Action("addNumberStarTreasure", "Add Treasure Hunt Stars", 100_000_000, _treasure_stars)],
    [Action("updateLevelAstrolabe", "Max Star Chart Level", 0, _astrolabe_level, 50),
     Action("updateLevelRoomShipTechnology", "Ship Rooms & Research to Main Level", 0, _rooms_and_research, 50)],
    [Action("resetSmelting", "Reset Smelting", 0,
            _reset("t_smelting", {"smelt_times": 0}, "Smelting reset.", "This character has not unlocked smelting.")),
     Action("resetTreasure", "Reset Treasure Hunt", 9999, _reset_treasure),
     Action("resetElement", "Reset Element Game", 0,
            _reset("t_element_sys", ELEMENT_RESET, "Element game reset.", _NOT_ELEMENT)),
     Action("resetGetHaki", "Reset Haki Turns", 0,
            _reset("t_haki", HAKI_RESET, "Haki turns reset.", "This character has not unlocked haki."))],
    [Action("addMainHero1Level", "Main Hero +1 Level", 1, _master_levels, 50),
     Action("addPartnerHeroLevel", "Crew to Main Hero's Level & Rebirth", 0, _crew_levels, 50)],
    [Action("addShopStarPoint", "Star Shop Points", 1_000_000, _shop_points("starpoint")),
     Action("addShopCardChip", "Card Shop Chips", 10_000_000, _shop_points("unbindPoint")),
     Action("addShopDonation", "World Tree Donation", 1_000_000, _shop_points("contribute")),
     Action("addShopHeroPoint", "World Tree Hero Points", 1_000_000, _shop_points("heroPoint"))],
    [Action("addShopResource", "Boat / Arena / Scratch Card Shop Points", 1_000_000, _shop_points("resource"), 50)],
    [Action("addBalance", "Add Website Balance", 1_000_000_000, _balance, 100)],
]
ACTIONS = {a.key: a for row in ROWS for a in row}
#: The buttons that open a page of their own.
PAGES = {"sendHeroWithMail": "Add Crewmate to Account", "sendItemWithMail": "Add Item to Account",
         "showDetailAccount": "Show Account Details"}


def run(gm: GmTool, key: str, target_name: str, amount_text: str) -> str:
    """One button: the message to show."""
    action = ACTIONS.get(key)
    if action is None:
        raise Refused("Unknown button.")
    target = gm.find(target_name)
    amount = action.default
    if amount_text.strip():
        try:
            amount = int(amount_text.replace(",", "").strip())
        except ValueError:
            raise Refused("The amount must be a whole number.") from None
        if not 0 < amount <= CAP:
            raise Refused(f"The amount must be between 1 and {CAP:,}.")
    try:
        message = action.run(gm, target, amount)
    except RpcError as error:
        raise Refused(f"The game refused it: {error}") from None
    log.info("GM tool: %s for %s (uid %d), amount %d", key, target.uname, target.uid, amount)
    return f"{target.uname}: {message}"


# -- pages ------------------------------------------------------------------------------------------------------
def _esc(value: Any) -> str:
    return html.escape(str(value))


def page(body: str, title: str = "Pirate King GM Tool") -> str:
    return _LAYOUT.format(title=_esc(title), body=body, year=time.strftime("%Y"))


def main_page(target: str, amount: str, message: str, error: bool) -> str:
    rows = []
    for row in ROWS:
        buttons = "".join(
            f'<button style="width:{a.width}%" type="submit" class="brk-btn" name="action" value="{a.key}" '
            f'title="{_esc(_hint(a))}">{_esc(a.label)}</button>' for a in row)
        rows.append(f'<div class="btn-group">{buttons}</div>')
    pages = "".join(f'<button style="width:{100 // len(PAGES)}%" type="submit" class="brk-btn" name="page" '
                    f'value="{k}">{_esc(v)}</button>' for k, v in PAGES.items())
    return page('<form method="post" action="/admin">' + _notice(message, error) + _account_box(target, amount)
                + '<div class="titleMain"><div class="title"><p>Basic functions</p></div></div>'
                + "".join(rows) + f'<div class="btn-group">{pages}</div></form>')


def _hint(action: Action) -> str:
    return f"Default amount: {action.default:,}" if action.default else "No amount needed"


def _notice(message: str, error: bool) -> str:
    if not message:
        return ""
    return f'<div class="msg {"err" if error else "ok"}">{_esc(message)}</div>'


def _account_box(target: str, amount: str) -> str:
    return ('<div class="note"><span class="blinking">SERVER IS RUNNING</span></div>'
            '<div class="login"><div class="bgInput"><input type="text" name="target" '
            f'value="{_esc(target)}" placeholder="Game account name (or character name)" autofocus></div>'
            f'<div class="bgInput"><input type="text" name="amount" value="{_esc(amount)}" '
            'placeholder="Amount (empty: the default)" inputmode="numeric"></div></div>')


def setup_page(message: str, local: bool) -> str:
    if not local:
        return page(_notice("The GM tool has no password yet. Open it on the server PC itself "
                            "(http://localhost:8080/admin) to set one.", True))
    return page(_notice(message, True) + '<div class="titleMain"><div class="title"><p>Set the GM password</p></div>'
                '</div><form method="post" action="/admin/setup"><div class="login">'
                '<div class="bgInput"><input type="password" name="password" placeholder="New GM password '
                '(8 or more characters)" required minlength="8" autofocus></div><div class="bgInput"><input '
                'type="password" name="password2" placeholder="Password again" required minlength="8"></div></div>'
                '<div class="btn-group"><button class="brk-btn" style="width:100%">Set password</button></div>'
                '</form>')


def login_page(message: str) -> str:
    return page(_notice(message, True) + '<div class="titleMain"><div class="title"><p>Enter the GM password to use '
                'the tool</p></div></div><form method="post" action="/admin/login"><div class="login">'
                '<div class="bgInput"><input type="password" name="password" placeholder="GM password" required '
                'autofocus></div></div><div class="btn-group"><button class="brk-btn" style="width:100%">Log in'
                '</button></div></form>')


def hero_page(gm: GmTool, target: str, which: str, message: str, error: bool) -> str:
    """``AddHeroToAccount.php``"""
    haki = which == "haki"
    heroes = [h for h in gm.heroes() if (int(h.get("nameColor") or 0) >= 5 if haki
                                          else h.get("htid") == h.get("modelId"))]
    rows = "".join(
        f'<tr><td><img loading="lazy" src="{HERO_PICTURES}{_esc(h.get("bigHeadImg", ""))}" alt=""></td>'
        f'<td><b>{_esc(h["htid"])}</b></td><td><b>{_esc(h.get("name", "").strip())}</b></td>'
        f'<td>Stars: {_esc(h.get("starLevel", ""))}</td><td><button class="pick" type="submit" name="id" '
        f'value="{_esc(h["htid"])}">Add</button></td></tr>' for h in heroes)
    return _list_page("hero", target, message, error,
                      [("all", "All crewmates"), ("haki", "Haki crewmates")], which,
                      "Crewmate ID", "Add crewmate", "Picture</th><th>ID</th><th>Name</th><th>Info</th><th>",
                      rows, "Crewmates join the tavern (recruit them there).")


def item_page(gm: GmTool, target: str, which: str, message: str, error: bool) -> str:
    """``AddItemToAccount.php``"""
    if which not in ITEM_LISTS:
        which = "all"
    items = [i for i in gm.items() if _in_list(which, int(i.get("type") or 0))]
    rows = "".join(
        f'<tr><td>{_picture(ITEM_PICTURES, i.get("picture", ""))}</td>'
        f'<td><b>{_esc(i["id"])}</b></td><td><b>{_esc(i.get("name", ""))}</b></td>'
        f'<td class="lv">{_esc(i.get("level", "-"))}</td>'
        f'<td class="desc">{_esc(i.get("info", ""))}</td><td><button class="pick" type="submit" name="id" '
        f'value="{_esc(i["id"])}">Send</button></td></tr>' for i in items)
    return _list_page("item", target, message, error, [(k, v[0]) for k, v in ITEM_LISTS.items()], which,
                      "Item ID", "Send item", "Picture</th><th>ID</th><th>Name</th><th>Use level</th><th width=\"400\">"
                      "Description"
                      "</th><th>", rows, "Five stacks of the item arrive by mail.")


def _use_level(row: Any, entry: dict[str, str]) -> str:
    """The level needed to use the item: the server's equipment level (``hero_level``, with ``rebirth_num``) or
    fashion / pet / fruit level (``lvLimit``), or the client's ``use_minRoleLv``; "-" when there is none."""
    def number(value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    level = max(number(row.get("hero_level")), number(row.get("lvLimit")), number(entry.get("use_minRoleLv")))
    rebirth = number(row.get("rebirth_num"))
    text = f"Lv. {level}" if level > 1 else "-"
    return f"{text} (rebirth {rebirth})" if rebirth > 0 else text


def _in_list(which: str, item_type: int) -> bool:
    types = ITEM_LISTS[which][1]
    if types is None:
        return True
    if which == "misc":
        return item_type not in _LISTED_TYPES
    return item_type in types


def _picture(folder: str, name: str) -> str:
    if not name:
        return '<span class="nopic">no picture</span>'
    return f'<img loading="lazy" src="{folder}{_esc(name)}" alt="">'


def _list_page(kind: str, target: str, message: str, error: bool, lists: list[tuple[str, str]], which: str,
               id_label: str, button: str, head: str, rows: str, note: str) -> str:
    tabs = "".join(f'<button style="width:{100 // len(lists)}%" type="submit" class="brk-btn'
                   f'{" on" if k == which else ""}" name="list" value="{k}" formnovalidate>{_esc(v)}</button>'
                   for k, v in lists)
    return page(
        f'<form method="post" action="/admin/{kind}">' + _notice(message, error)
        + '<div class="login"><div class="bgInput"><input type="text" name="target" '
        f'value="{_esc(target)}" placeholder="Game account name (or character name)"></div>'
        f'<div class="bgInput"><input type="text" name="manual" placeholder="{_esc(id_label)}" '
        'inputmode="numeric"></div></div>'
        f'<div class="btn-group"><button style="width:100%" type="submit" class="brk-btn" name="id" value="manual">'
        f'{_esc(button)}</button></div><p class="hint">{_esc(note)}</p><div class="btn-group">{tabs}</div>'
        f'<div class="table-users"><div class="scroll"><table><tr><th>{head}</th></tr>{rows}</table></div></div>'
        '<p><a href="/admin">&larr; Back</a></p></form>')


def detail_page(rows: list[tuple[str, str]], message: str) -> str:
    table = "".join(f"<tr><td>{_esc(k)}</td><td><b>{_esc(v)}</b></td></tr>" for k, v in rows)
    return page(_notice(message, True) + '<div class="titleMain"><div class="title"><p>Account details</p></div></div>'
                f'<div class="table-users"><table class="detail">{table}</table></div>'
                '<p><a href="/admin">&larr; Back</a></p>')


_LAYOUT = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{{margin:0;background:#0b0d1a;font:16px "Segoe UI",Arial,sans-serif;color:#68778b;text-align:center}}
.Wrapper{{background:url(/WebRes/gm-wrapper.jpg) no-repeat center 0;min-height:100vh}}
.Wrapper_bottom{{background:url(/WebRes/gm-footer.jpg) no-repeat center bottom;padding-bottom:20px}}
.headerNav{{background:url(/WebRes/gm-nav.jpg) repeat-x;height:56px;line-height:56px;text-align:left}}
.headerNav a{{color:#ebce82;margin:0 18px;text-decoration:none;font-weight:bold}}
.headerNav a:hover{{color:#fff}}
.main{{width:1000px;max-width:96%;margin:430px auto 0;padding:10px 0 30px;background:rgba(6,5,9,.82);
border:1px solid #24223c}}
.title{{background:url(/WebRes/gm-title.png) no-repeat center 0;height:75px;max-width:707px;margin:0 auto}}
.title p{{color:aqua;font-weight:bold;font-size:19px;margin:0;padding:24px 10px}}
.note{{margin:18px 0}} .blinking{{font-size:26px;font-weight:bold;animation:blink 1.2s infinite}}
@keyframes blink{{0%,49%{{color:orange}}60%,99%{{color:transparent}}100%{{color:red}}}}
.login{{margin:8px auto 18px}}
.bgInput{{background:#060509;border:1px solid #24223c;width:50%;margin:0 auto 2px}}
input{{height:40px;font-size:18px;text-align:center;background:transparent;color:#a9b6c8;border:0;width:100%}}
.btn-group{{width:95%;margin:0 auto 6px;display:flex}}
.brk-btn{{position:relative;background:#18181B;color:aqua;text-transform:uppercase;border:.2em solid aqua;
padding:.5em .6em;cursor:pointer;font-size:13px;margin:0 2px}}
.brk-btn:hover{{background:#1D2033;color:#fff}} .brk-btn.on{{background:#0d4a57;color:#fff}}
.msg{{width:80%;margin:10px auto;padding:10px;font-size:17px;font-weight:bold}}
.msg.ok{{background:#0e2e1c;color:#6f6;border:1px solid #2a6}} .msg.err{{background:#331013;color:#f88;
border:1px solid #a33}}
.hint{{color:#8a96a8;font-size:14px}}
.table-users{{width:95%;margin:0 auto;border:1px solid #24223c}}
.scroll{{height:520px;overflow-y:scroll}}
table{{width:100%;border-collapse:collapse;color:#c8d0dc;font-size:14px}}
th{{background:#1D2033;color:aqua;padding:8px;position:sticky;top:0}}
td{{border-top:1px solid #24223c;padding:6px}} td img{{max-width:80px;max-height:80px}}
span.nopic{{color:#77738f;font-size:11px}}
td.desc{{text-align:left;font-size:12px}} td.lv{{white-space:nowrap}}
table.detail td{{text-align:left;padding:6px 20px}}
.pick{{background:#0d4a57;color:#fff;border:1px solid aqua;padding:5px 12px;cursor:pointer}}
a{{color:#6fdc6f}} a:hover{{color:red}}
.footer{{color:#88775e;font-size:12px;padding:20px}}
</style></head>
<body><div class="Wrapper"><div class="Wrapper_bottom">
<div class="headerNav"><a href="/">Home</a><a href="/member">Member</a><a href="/admin">GM Tool</a>
<a href="/admin/logout" onclick="document.getElementById('gmout').submit();return false">Log out of the GM tool
</a></div>
<form id="gmout" method="post" action="/admin/logout"></form>
<div class="main">{body}</div>
<div class="footer">Pirate King GM Tool &middot; Server 1 &middot; {year}</div>
</div></div></body></html>
"""
