"""The website in front of the game (``www/index.php``, ``member.php``, ``app/sys``, ``app/Game`` of the original).

The original site was PHP on a separate database: a home page with Log in / Register, a member page (greeting,
change password, log out, the account's rank and balance, and app cards: Start game, Exchange & top up, Webshop,
Playground, Support), and Start game's server list, whose button opened the game page for the account's id. It built
its SQL from the request text, kept passwords as given and loaded an anti-devtools script (``f12.js``), so it is not
served; these pages are rebuilt with its layout, background and pictures, in English.

* Accounts live in ``t_web_account`` (made on first use). Passwords and the security code (for "Forgot password")
  are stored as salted PBKDF2 hashes. Account ids are the game's ``pid``, from 1000 on (as the original's first).
* A login is a random token in an ``HttpOnly`` cookie, kept in memory: restarting the server logs everybody out.
* Every account also has its own random link key (``link_key``), made at registration (and for older accounts when
  the server starts). The account's game link is ``/play/<key>``: it opens the Play page without logging in, and the
  key is what the game client sends as ``pid`` (``user.login`` turns it back into the account id), so knowing an
  account's number is not enough to play it. Anyone with the link can play the account, so it is shown only on the
  member page.
* Play pops up the server list ("Server 1"); its button opens the account's link in a new tab.
* Exchange & top up (``app/dh``, also the Top up button): the account's balance (``balance``; every account starts
  with 1,000,000,000, the original's sign-up gift ``$fuli``) becomes game gold at 10,000 gold per point
  (``$bili``) for one of the account's characters, as a top-up (``user.add_gold_for_pay``, the original's
  ``hzw_recharge.php`` -> ``AddOrder.php`` -> ``User::addGold4BBpay``: VIP level, top-up record).
* Admin opens the GM tool (``gm.py``, the original's ``_admincp_v4``).

The original's "PGaming" branding (footer, server button, the Top up button's YouTube link) is left out.
🧪 Not in the original: the Webshop and Playground cards are shown but not available (their pages were not in the
original server's files), nor is Support (it opened the original operator's QQ chat); rank and points show the
original's defaults. An exchange is refused past the game's 2,000,000,000 gold cap.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from ...persistence.db import Database
from ...rpc import RpcError

STATIC_DIR = Path(__file__).parent
STATIC_PREFIX = "/WebRes/"
STATIC_FILES = {p.name for p in STATIC_DIR.iterdir() if p.suffix in (".png", ".jpg")}
TABLE = "t_web_account"
FIRST_ID = 1000
COOKIE = "pk_session"
ITERATIONS = 200_000
#: ``reg.php``'s checks: an account name starts with a letter; names, passwords and codes have 6 characters or more.
NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{5,31}")
MIN_SECRET = 6
MAX_SECRET = 64
SITE_TITLE = "PIRATE KING"
SERVER_NAME = "Server 1"
#: ``$fuli``: every account's starting balance; ``$bili``: game gold per balance point
WELCOME_BALANCE = 1_000_000_000
GOLD_PER_POINT = 10_000
#: the exchange page's ``compare#<=10000000`` check
MAX_EXCHANGE = 10_000_000
#: A link key: ``secrets.token_urlsafe(18)`` (24 characters of ``A-Za-z0-9_-``).
KEY_RE = re.compile(r"[A-Za-z0-9_-]{24}")


def new_key() -> str:
    return secrets.token_urlsafe(18)


def _hash(secret: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, ITERATIONS).hex()


@dataclass
class Response:
    status: int
    body: bytes
    ctype: str = "text/html; charset=utf-8"
    headers: list[tuple[str, str]] = field(default_factory=list)


def redirect(location: str, *headers: tuple[str, str]) -> Response:
    return Response(303, b"", "text/plain", [("Location", location), *headers])


class Accounts:
    """The website's accounts (``account`` table of the original site)."""

    def __init__(self, db: Database) -> None:
        self.db = db
        db.conn.execute(
            f"CREATE TABLE IF NOT EXISTS {TABLE} (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, "
            "salt TEXT NOT NULL, password TEXT NOT NULL, code TEXT NOT NULL, created INTEGER NOT NULL)")
        columns = {row[1] for row in db.conn.execute(f"PRAGMA table_info({TABLE})")}
        if "link_key" not in columns:
            db.conn.execute(f"ALTER TABLE {TABLE} ADD COLUMN link_key TEXT")
        if "balance" not in columns:
            db.conn.execute(f"ALTER TABLE {TABLE} ADD COLUMN balance INTEGER NOT NULL DEFAULT {WELCOME_BALANCE}")
        db.conn.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {TABLE}_link_key ON {TABLE} (link_key)")
        for (account,) in db.conn.execute(f"SELECT id FROM {TABLE} WHERE link_key IS NULL").fetchall():
            db.conn.execute(f"UPDATE {TABLE} SET link_key = ? WHERE id = ?", (new_key(), account))

    def register(self, name: str, password: str, code: str) -> int | str:
        """The new account's id, or why it was refused."""
        if not NAME_RE.fullmatch(name):
            return "The account name must start with a letter and have 6 to 32 letters, digits or _."
        if not MIN_SECRET <= len(password) <= MAX_SECRET or not MIN_SECRET <= len(code) <= MAX_SECRET:
            return "The password and the security code must have 6 to 64 characters."
        if self.db.conn.execute(f"SELECT 1 FROM {TABLE} WHERE name = ?", (name,)).fetchone():
            return "That account name is taken."
        salt = secrets.token_bytes(16)
        last = self.db.conn.execute(f"SELECT MAX(id) FROM {TABLE}").fetchone()[0]
        account = max(int(last or 0) + 1, FIRST_ID)
        self.db.conn.execute(
            f"INSERT INTO {TABLE} (id, name, salt, password, code, created, link_key) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (account, name, salt.hex(), _hash(password, salt), _hash(code, salt), int(time.time()), new_key()))
        return account

    def _row(self, name: str) -> Any:
        return self.db.conn.execute(f"SELECT id, name, salt, password, code FROM {TABLE} WHERE name = ?",
                                    (name,)).fetchone()

    def login(self, name: str, password: str) -> int | None:
        row = self._row(name)
        if row is None or len(password) > MAX_SECRET:
            return None
        return int(row["id"]) if hmac.compare_digest(_hash(password, bytes.fromhex(row["salt"])),
                                                     row["password"]) else None

    def name(self, account: int) -> str:
        row = self.db.conn.execute(f"SELECT name FROM {TABLE} WHERE id = ?", (account,)).fetchone()
        return str(row["name"]) if row else ""

    def key(self, account: int) -> str:
        """The account's link key."""
        row = self.db.conn.execute(f"SELECT link_key FROM {TABLE} WHERE id = ?", (account,)).fetchone()
        return str(row["link_key"]) if row else ""

    def by_key(self, key: str) -> int | None:
        """The account a link key belongs to."""
        if not KEY_RE.fullmatch(key):
            return None
        row = self.db.conn.execute(f"SELECT id FROM {TABLE} WHERE link_key = ?", (key,)).fetchone()
        return int(row["id"]) if row else None

    def balance(self, account: int) -> int:
        row = self.db.conn.execute(f"SELECT balance FROM {TABLE} WHERE id = ?", (account,)).fetchone()
        return int(row["balance"]) if row else 0

    def spend(self, account: int, points: int) -> bool:
        """Take ``points`` off the balance; False if it has fewer."""
        cursor = self.db.conn.execute(f"UPDATE {TABLE} SET balance = balance - ? WHERE id = ? AND balance >= ?",
                                      (points, account, points))
        return cursor.rowcount == 1

    def refund(self, account: int, points: int) -> None:
        self.db.conn.execute(f"UPDATE {TABLE} SET balance = balance + ? WHERE id = ?", (points, account))

    def new_link(self, account: int) -> None:
        """Replace the account's link key: the old link stops working."""
        self.db.conn.execute(f"UPDATE {TABLE} SET link_key = ? WHERE id = ?", (new_key(), account))

    def set_password(self, account: int, password: str) -> None:
        row = self.db.conn.execute(f"SELECT salt FROM {TABLE} WHERE id = ?", (account,)).fetchone()
        self.db.conn.execute(f"UPDATE {TABLE} SET password = ? WHERE id = ?",
                             (_hash(password, bytes.fromhex(row["salt"])), account))

    def check_code(self, name: str, code: str) -> int | None:
        row = self._row(name)
        if row is None or len(code) > MAX_SECRET:
            return None
        return int(row["id"]) if hmac.compare_digest(_hash(code, bytes.fromhex(row["salt"])), row["code"]) else None


class Portal:
    def __init__(self, accounts: Accounts, play_page: Any, server_name: str = SERVER_NAME, world: Any = None,
                 client_root: Path | None = None) -> None:
        """``play_page(host_header, account, key)``: the page that opens the game. With ``world`` (the
        game's), the Exchange page and the GM tool work."""
        self.accounts = accounts
        self.play_page = play_page
        self.server_name = server_name
        self.sessions: dict[str, int] = {}
        self.world = world
        self.gm: Any = None
        if world is not None:
            from .gm import GmTool

            self.gm = GmTool(world, client_root)
        self._gm_failures: list[float] = []

    # -- requests ------------------------------------------------------------------------------------------------
    def handles(self, path: str) -> bool:
        return path in ("/", "/index.html", "/member", "/servers", "/play", "/login", "/register", "/logout",
                        "/password", "/forgot", "/newlink", "/exchange", "/admin") or path.startswith(
            (STATIC_PREFIX, "/play/", "/admin/"))

    def account(self, headers: dict[str, str]) -> int | None:
        for part in headers.get("cookie", "").split(";"):
            key, _, value = part.strip().partition("=")
            if key == COOKIE and value in self.sessions:
                return self.sessions[value]
        return None

    def respond(self, method: str, path: str, query: dict[str, list[str]], form: dict[str, list[str]],
                headers: dict[str, str]) -> Response:
        if path.startswith(STATIC_PREFIX):
            return self._static(path[len(STATIC_PREFIX):])
        if path == "/admin" or path.startswith("/admin/"):
            return self._admin(method, path, form, headers)
        account = self.account(headers)
        msg = (query.get("msg") or [""])[0][:200]
        if method == "POST":
            return self._post(path, form, account, headers)
        if path.startswith("/play/"):
            owner = self.accounts.by_key(path[len("/play/"):])
            if owner is None:
                return redirect("/?msg=That+game+link+is+not+valid+(any+more).")
            return Response(200, self.play_page(headers.get("host", ""), owner, self.accounts.key(owner))
                            .encode("utf-8"))
        if path in ("/", "/index.html"):
            return redirect("/member") if account else self._page(self._home(msg), None)
        if account is None:
            return redirect("/?msg=" + "Please+log+in+first.")
        if path == "/member":
            return self._page(self._member(account, msg, headers.get("host", "")), account)
        if path == "/servers":
            return self._page(self._servers(account), account)
        if path == "/exchange":
            return self._page(self._exchange(account, msg), account)
        if path == "/play":
            return redirect("/play/" + self.accounts.key(account))
        return Response(404, b"not found", "text/plain")

    def _post(self, path: str, form: dict[str, list[str]], account: int | None, headers: dict[str, str]) -> Response:
        def get(key: str) -> str:
            return (form.get(key) or [""])[0]

        if path == "/login":
            found = self.accounts.login(get("name").strip(), get("password"))
            if found is None:
                return redirect("/?msg=Wrong+account+name+or+password.")
            return self._log_in(found)
        if path == "/register":
            if get("password") != get("password2"):
                return redirect("/?msg=The+two+passwords+differ.")
            result = self.accounts.register(get("name").strip(), get("password"), get("code"))
            if isinstance(result, str):
                return redirect("/?msg=" + result.replace(" ", "+"))
            return self._log_in(result)
        if path == "/forgot":
            found = self.accounts.check_code(get("name").strip(), get("code"))
            if found is None:
                return redirect("/?msg=Wrong+account+name+or+security+code.")
            if not MIN_SECRET <= len(get("password")) <= MAX_SECRET:
                return redirect("/?msg=The+password+must+have+6+to+64+characters.")
            self.accounts.set_password(found, get("password"))
            return self._log_in(found)
        if account is None:
            return redirect("/")
        if path == "/logout":
            for token, owner in list(self.sessions.items()):
                if owner == account and token in headers.get("cookie", ""):
                    del self.sessions[token]
            return redirect("/", ("Set-Cookie", f"{COOKIE}=; Path=/; Max-Age=0"))
        if path == "/password":
            if self.accounts.login(self.accounts.name(account), get("old")) is None:
                return redirect("/member?msg=The+current+password+is+wrong.")
            if not MIN_SECRET <= len(get("password")) <= MAX_SECRET:
                return redirect("/member?msg=The+password+must+have+6+to+64+characters.")
            self.accounts.set_password(account, get("password"))
            return redirect("/member?msg=Password+changed.")
        if path == "/exchange":
            return redirect("/exchange?msg=" + quote_plus(self._do_exchange(account, get("uid"), get("points"))))
        if path == "/newlink":
            self.accounts.new_link(account)
            return redirect("/member?msg=New+game+link+made;+the+old+one+no+longer+works.")
        return Response(404, b"not found", "text/plain")

    def _log_in(self, account: int) -> Response:
        token = secrets.token_urlsafe(32)
        self.sessions[token] = account
        return redirect("/member", ("Set-Cookie", f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax"))

    @staticmethod
    def _static(name: str) -> Response:
        if name not in STATIC_FILES:
            return Response(404, b"not found", "text/plain")
        ctype = "image/png" if name.endswith(".png") else "image/jpeg"
        return Response(200, (STATIC_DIR / name).read_bytes(), ctype)

    # -- pages ---------------------------------------------------------------------------------------------------
    def _page(self, content: str, account: int | None) -> Response:
        if account is None:
            panel = (f'<strong>Log in to your account to enter the game</strong>'
                     f'<span class="right"><button class="btn yellow" onclick="show(\'login\')">Log in</button> '
                     f'<button class="btn dot" onclick="show(\'register\')">Register</button></span><hr>'
                     f'<p class="center">《{SITE_TITLE}》 Offline edition</p>')
            member = '<a class="nav" onclick="show(\'login\')" href="#"><b>&#9787;</b>Member</a>'
        else:
            name = html.escape(self.accounts.name(account))
            panel = (f'<strong>Hello <span class="dot-text">{name}</span></strong>'
                     f'<span class="right"><button class="btn sub" onclick="show(\'password\')">Change password'
                     f'</button> <form method="post" action="/logout" class="inline"><button class="btn dot">Log out'
                     f'</button></form></span><hr><div class="tiles">'
                     f'<div title="Top up to raise your rank"><b>Member</b><br>Rank</div>'
                     f'<div title="The account\'s balance, for the Exchange page"><b>'
                     f'{self.accounts.balance(account):,}</b><br>Balance</div>'
                     f'<div title="Points from top-ups, for the web shop"><b>Not active</b><br>Points</div></div>')
            member = '<a class="nav" href="/member"><b>&#9787;</b>Member</a>'
        page = _LAYOUT.format(title=SITE_TITLE, member=member, panel=panel, content=content,
                              dialogs=_DIALOGS if account is None else _PASSWORD_DIALOG + self._server_popup(account))
        return Response(200, page.encode("utf-8"))

    @staticmethod
    def _notice(msg: str) -> str:
        return f'<p class="notice">{html.escape(msg)}</p>' if msg else ""

    def _home(self, msg: str) -> str:
        return self._notice(msg) + _NEWS

    def _member(self, account: int, msg: str, host: str = "") -> str:
        link = f"/play/{self.accounts.key(account)}"
        shown = html.escape((f"http://{host}" if re.fullmatch(r"[A-Za-z0-9.\-]{1,253}(:\d{1,5})?", host) else "")
                            + link)
        link_box = ('<div class="tab">Your game link</div><p>This link is only for this account: it opens the game '
                    'without logging in, so keep it to yourself.</p>'
                    f'<p><input class="link" readonly value="{shown}" onclick="this.select()"> '
                    f'<a class="btn main" href="{html.escape(link)}">Open</a></p>'
                    '<form method="post" action="/newlink" onsubmit="return confirm(\'Make a new link? The old one '
                    'will stop working.\')"><button class="btn sub">Make a new link</button></form>')
        exchange = "/exchange" if self.world is not None else ""
        cards = [("gcds-dragon-512.png", "Play", "/servers"),
                 ("gift_256x256.png", "Exchange &amp; top up", exchange),
                 ("shop256.png", "Webshop", ""), ("disney_dax_pink_19.png", "Playground", ""),
                 ("receptionist.png", "Support", "")]
        items = []
        for picture, label, link in cards:
            popup = ' onclick="show(\'servers\');return false"' if link == "/servers" else ""
            button = (f'<a class="btn main block" href="{link}"{popup}>{label}</a>' if link else
                      f'<span class="btn gray block" title="Not available on this server">{label}</span>')
            items.append(f'<div class="card"><img src="{STATIC_PREFIX}{picture}" alt="">{button}</div>')
        return (self._notice(msg) + f'<p class="muted">Account {account}</p><div class="tab">GAME</div>'
                f'<div class="cards">{"".join(items)}</div>' + link_box)

    def _servers(self, account: int) -> str:
        return (f'<div class="tab">Choose a server</div>{self._server_buttons(account)}'
                '<p><a href="/member">&larr; Back</a></p>')

    def _server_buttons(self, account: int) -> str:
        link = html.escape(f"/play/{self.accounts.key(account)}")
        return (f'<div class="servers"><a class="btn main big" href="{link}" target="_blank" onclick="hide()">S1 '
                f'<span class="badge">{html.escape(self.server_name)}</span></a></div>'
                '<p class="muted">The game opens in a new browser tab.</p>')

    def _server_popup(self, account: int) -> str:
        """The server list that Play pops up (``/servers`` is the same list as a page)."""
        return (f'<div class="modal" id="servers"><div class="box"><h3>Choose a server</h3>'
                f'{self._server_buttons(account)}<button class="btn gray" type="button" onclick="hide()">Close'
                '</button></div></div>')

    # -- exchange (``app/dh``) -----------------------------------------------------------------------------------
    def _characters(self, account: int) -> list[tuple[int, str]]:
        if self.world is None:
            return []
        rows = self.world.database.conn.execute(
            "SELECT uid, uname FROM t_user WHERE pid = ? AND status != 0 ORDER BY uid", (account,)).fetchall()
        return [(int(r["uid"]), str(r["uname"])) for r in rows]

    def _exchange(self, account: int, msg: str) -> str:
        if self.world is None:
            return self._notice("The exchange is not available on this server.")
        characters = self._characters(account)
        if characters:
            choices = "".join(
                f'<label class="pick"><input type="radio" name="uid" value="{uid}" required'
                f'{" checked" if i == 0 else ""}> {html.escape(name)}</label>'
                for i, (uid, name) in enumerate(characters))
        else:
            choices = '<span class="muted">No character yet: start the game once to create one.</span>'
        balance = self.accounts.balance(account)
        return (self._notice(msg) + '<div class="tab">Exchange &amp; top up</div>'
                f'<p class="center"><b>Exchange rate: 1 balance point = {GOLD_PER_POINT:,} gold.</b><br>'
                'The gold arrives as a top-up (it counts for VIP and the top-up rewards).</p>'
                '<form method="post" action="/exchange" class="exchange">'
                f'<label>Choose a server</label><div><label class="pick"><input type="radio" checked disabled> '
                f'S1. {html.escape(self.server_name)}</label></div>'
                f'<label>Choose a character on the server</label><div>{choices}</div>'
                f'<label>Points to exchange (balance: {balance:,})</label>'
                f'<input name="points" required inputmode="numeric" pattern="[0-9]+" '
                f'title="A whole number from 1 to {min(balance, MAX_EXCHANGE):,}">'
                f'<button class="btn main block"{"" if characters else " disabled"}>Confirm exchange</button></form>'
                '<p><a href="/member">&larr; Back</a></p>')

    def _do_exchange(self, account: int, uid_text: str, points_text: str) -> str:
        from ...modules import user

        if self.world is None:
            return "The exchange is not available on this server."
        try:
            uid, points = int(uid_text), int(points_text.replace(",", "").strip())
        except ValueError:
            return "Please choose a character and enter a whole number."
        if uid not in dict(self._characters(account)):
            return "Please choose one of your characters."
        if not 0 < points <= MAX_EXCHANGE:
            return f"The number must be between 1 and {MAX_EXCHANGE:,}."
        if not self.accounts.spend(account, points):
            return "Exchange failed: the balance is too low."
        try:
            user.add_gold_for_pay(self.world, uid, points * GOLD_PER_POINT)
        except Exception as error:  # nothing was added: the points go back
            self.accounts.refund(account, points)
            if "cap" in str(error):
                return "Exchange failed: the character's gold would pass 2,000,000,000."
            raise
        return f"Exchange done: {points * GOLD_PER_POINT:,} gold. Online characters see it at once."

    # -- the GM tool (``_admincp_v4``) ----------------------------------------------------------------------------
    def _admin(self, method: str, path: str, form: dict[str, list[str]], headers: dict[str, str]) -> Response:
        from . import gm as tool

        def get(key: str) -> str:
            return (form.get(key) or [""])[0]

        def show(body: str) -> Response:
            return Response(200, body.encode("utf-8"), headers=[("Cache-Control", "no-store")])

        if self.gm is None:
            return Response(404, b"not found", "text/plain")
        local = headers.get(":peer", "") in tool.LOCAL_PEERS
        cookie = f"{tool.COOKIE}={{}}; Path=/; HttpOnly; SameSite=Strict"
        if not self.gm.has_password():
            if method == "POST" and path == "/admin/setup" and local:
                password = get("password")
                if len(password) < 8 or len(password) > 64:
                    return show(tool.setup_page("The password must have 8 to 64 characters.", local))
                if password != get("password2"):
                    return show(tool.setup_page("The two passwords differ.", local))
                self.gm.set_password(password)
                return redirect("/admin", ("Set-Cookie", cookie.format(self.gm.log_in())))
            return show(tool.setup_page("", local))
        if method == "POST" and path == "/admin/login":
            now = time.time()
            self._gm_failures = [t for t in self._gm_failures if now - t < 300]
            if len(self._gm_failures) >= 10:
                return show(tool.login_page("Too many wrong passwords: wait 5 minutes."))
            if not self.gm.check_password(get("password")):
                self._gm_failures.append(now)
                return show(tool.login_page("Wrong GM password."))
            return redirect("/admin", ("Set-Cookie", cookie.format(self.gm.log_in())))
        if not self.gm.logged_in(headers):
            return show(tool.login_page(""))
        if method == "POST" and path == "/admin/logout":
            self.gm.log_out(headers)
            return redirect("/", ("Set-Cookie", f"{tool.COOKIE}=; Path=/; Max-Age=0"))
        target, amount = get("target"), get("amount")
        if method != "POST":
            return show(tool.main_page("", "", "", False))
        if path in ("/admin/hero", "/admin/item"):
            return show(self._admin_list(path[len("/admin/"):], form))
        page_key = get("page")
        if page_key in ("sendHeroWithMail", "sendItemWithMail"):
            lister = tool.hero_page if page_key == "sendHeroWithMail" else tool.item_page
            return show(lister(self.gm, target, "all", "", False))
        if page_key == "showDetailAccount":
            try:
                return show(tool.detail_page(self.gm.detail(self.gm.find(target)), ""))
            except (tool.Refused, RpcError) as error:
                return show(tool.main_page(target, amount, str(error), True))
        try:
            message = tool.run(self.gm, get("action"), target, amount)
        except tool.Refused as error:
            return show(tool.main_page(target, amount, str(error), True))
        return show(tool.main_page(target, amount, message, False))

    def _admin_list(self, kind: str, form: dict[str, list[str]]) -> str:
        """``AddHeroToAccount.php`` / ``AddItemToAccount.php``: switch lists, or add the chosen one."""
        from ...modules import hero
        from . import gm as tool

        def get(key: str) -> str:
            return (form.get(key) or [""])[0].strip()

        lister = tool.hero_page if kind == "hero" else tool.item_page
        target, which, chosen = get("target"), get("list") or "all", get("id")
        if not chosen:
            return lister(self.gm, target, which, "", False)
        if chosen == "manual":
            chosen = get("manual")
        if not chosen.isdigit():
            return lister(self.gm, target, which, "Please enter a number as the ID.", True)
        try:
            found = self.gm.find(target)
            if kind == "hero":
                if not hero.add_new_hero_to_pub(self.world, found.uid, int(chosen)):
                    raise tool.Refused("This crewmate is already in the account, or there is no such crewmate.")
                message = f"{found.uname}: crewmate {chosen} added to the tavern."
            else:
                self.gm.send_items(found.uid, {int(chosen): self.gm._stack(int(chosen)) * 5})
                message = f"{found.uname}: item {chosen} sent to the mailbox. Check your mail!"
        except (tool.Refused, RpcError) as error:
            return lister(self.gm, target, which, str(error), True)
        return lister(self.gm, target, which, message, False)


#: The site must work in Coowon (Chromium 32), the browser that can run the game: no ``<dialog>``, ``closest``,
#: flexbox ``gap`` or CSS grid.
_LAYOUT = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{{margin:0;font:14px "Segoe UI",Arial,sans-serif;color:#333;background:#FAFAFA url(/WebRes/bj.jpg) center top
no-repeat}}
body>.main{{width:1000px;margin:200px auto 0}}
.top{{height:100px;display:flex;justify-content:space-between}}
.navs{{display:flex}}
a.nav{{display:block;margin-right:4px;width:116px;height:98px;background:#0ae;color:#fff;text-align:center;text-decoration:none;
line-height:30px;padding-top:6px;box-sizing:border-box}} a.nav b{{display:block;font-size:40px;line-height:46px}}
a.nav:hover{{background:#09c}}
.user{{width:520px;height:98px;background:#0ae;color:#fff;display:flex;box-sizing:border-box}}
.user img{{margin:9px}} .user .info{{flex:1;margin:10px 10px 0 0}} .user hr{{border:0;border-top:1px solid #6cf;
margin:6px 0}}
.right{{float:right}} .center{{text-align:center;margin:4px}} .inline{{display:inline}} .dot-text{{color:#e33}}
.tiles{{display:flex;justify-content:center}} .tiles div{{margin:0 2px;width:93px;height:40px;background:#3056c7;
text-align:center;font-size:12px;line-height:17px}} .tiles b{{color:yellow}}
.content{{background:#fff;border:1px solid #0ae;min-height:500px;padding:15px}}
.btn{{display:inline-block;border:0;color:#fff;padding:5px 10px;font-size:12px;cursor:pointer;
text-decoration:none;border-radius:3px}}
.btn.yellow{{background:#fc0}} .btn.dot{{background:#e33}} .btn.sub{{background:#f60}} .btn.main{{background:#0ae}}
.btn.gray{{background:#aaa;cursor:not-allowed}} .btn.block{{display:block;font-size:16px;padding:8px;margin-top:10px;
text-align:center}} .btn.big{{font-size:22px;padding:15px 25px;font-weight:bold;position:relative}}
.badge{{position:absolute;top:-10px;right:-10px;background:#e33;font-size:12px;padding:2px 6px;border-radius:8px}}
.tab{{border-bottom:2px solid #0ae;margin:10px 0 15px;font-weight:bold;color:#0ae;font-size:16px}}
.cards{{display:flex;flex-wrap:wrap}}
.card{{margin:0 12px 12px 0;width:178px;border:1px dashed #ccc;border-radius:8px;padding:10px;box-sizing:border-box}}
.card:hover{{box-shadow:0 6px 9px rgba(0,0,0,.175)}} .card img{{display:block;width:128px;height:128px;margin:0 auto}}
.servers{{padding:30px}} .muted{{color:#888}} input.link{{width:70%;padding:6px;font-family:monospace}}
.notice{{background:#fff3cd;border:1px solid #fc0;padding:8px}}
.news h3{{text-align:center;background:#169ADA;color:#fff;font-size:18px;padding:6px;margin:0 0 10px}}
.news blockquote{{border-left:4px solid #0ae;margin:0;padding:5px 15px;font-weight:bold;line-height:1.7}}
footer{{height:40px;width:1000px;margin:0 auto 60px;background:#339966;color:#fff;text-align:center;line-height:40px}}
form.exchange label{{display:block;margin:14px 0 6px;color:#0ae;font-weight:bold}}
form.exchange input[name=points]{{width:240px;padding:7px;text-align:center}} form.exchange .btn.block{{width:260px}}
label.pick{{display:inline-block;border:1px solid #0ae;padding:6px 14px;margin:0 6px 6px 0;color:#333;
font-weight:normal}}
.modal{{display:none;position:fixed;top:0;right:0;bottom:0;left:0;background:rgba(0,0,0,.6);z-index:100;
overflow:auto}} .modal .box{{background:#fff;border:1px solid #0ae;border-radius:6px;padding:20px;width:420px;
margin:130px auto 20px}} .modal h3{{margin-top:0;color:#0ae}}
.modal label{{display:block;margin:8px 0 3px}} .modal input{{width:100%;box-sizing:border-box;padding:7px}}
.modal .btn{{margin-top:12px;font-size:16px;padding:8px 20px}} .modal .servers{{padding:10px 0;text-align:center}}
.modal .btn.big{{font-size:22px;padding:15px 45px}}
</style></head>
<body><div class="main">
<div class="top"><div class="navs"><a class="nav" href="/"><b>&#8962;</b>Home</a>{member}
<a class="nav" href="/admin" target="_blank"><b>&#9881;</b>Admin</a>
<a class="nav" href="/exchange"><b>&#9733;</b>Top up</a></div>
<div class="user"><img src="/WebRes/logo1.png" width="80" height="80" alt=""><div class="info">{panel}</div></div></div>
<div class="content">{content}</div></div>
<footer>{title}</footer>
{dialogs}
<script>
function hide(){{var m=document.querySelectorAll('.modal');for(var i=0;i<m.length;i++)m[i].style.display='none';}}
function show(id){{hide();var m=document.getElementById(id);m.style.display='block';
var f=m.querySelector('input');if(f)f.focus();}}
document.onclick=function(e){{if(e.target.className==='modal')hide();}};
document.onkeydown=function(e){{if(e.keyCode===27)hide();}};
</script>
</body></html>
"""

_DIALOGS = """<div class="modal" id="login"><div class="box"><h3>Member login</h3><form method="post" action="/login">
<label>Account name</label><input name="name" required autofocus>
<label>Password</label><input name="password" type="password" required minlength="6">
<button class="btn sub">Log in now</button> <button class="btn gray" type="button"
onclick="show('forgot')">Forgot password</button>
<button class="btn gray" type="button" onclick="hide()">Close</button></form></div></div>
<div class="modal" id="register"><div class="box"><h3>Register</h3><form method="post" action="/register">
<label>Account name (starts with a letter, 6 or more characters)</label><input name="name" required minlength="6"
 pattern="[A-Za-z][A-Za-z0-9_]{5,31}">
<label>Password</label><input name="password" type="password" required minlength="6">
<label>Password again</label><input name="password2" type="password" required minlength="6">
<label>Security code (to recover the password; 6 or more characters)</label><input name="code" type="password"
 required minlength="6">
<button class="btn sub">Register</button>
<button class="btn gray" type="button" onclick="hide()">Close</button></form></div></div>
<div class="modal" id="forgot"><div class="box"><h3>Recover password</h3><form method="post" action="/forgot">
<label>Account name</label><input name="name" required>
<label>Security code</label><input name="code" type="password" required>
<label>New password</label><input name="password" type="password" required minlength="6">
<button class="btn sub">Set password</button>
<button class="btn gray" type="button" onclick="hide()">Close</button></form></div></div>
"""

_PASSWORD_DIALOG = """<div class="modal" id="password"><div class="box"><h3>Change password</h3>
<form method="post" action="/password">
<label>Current password</label><input name="old" type="password" required>
<label>New password</label><input name="password" type="password" required minlength="6">
<button class="btn sub">Change</button>
<button class="btn gray" type="button" onclick="hide()">Close</button></form></div></div>
"""

#: The original home page's notice, translated.
_NEWS = """<div class="news"><h3>PIRATE KING 2023</h3><blockquote>
What's new:<br>
1. Big Mom, Kaido (human form), Monkey D. Dragon, Tezoro, CP0 Lucci, CP0 Kaku, Kimono Queen, Wano Law, Wano Chopper,
Wano Zoro, Wano Kira, Kakutari, Quinn of the Three Disasters, Hanayo Nami, Germa Sanji, Gear 4 Snakeman Luffy,
Gear 4 Ape Luffy, Jack of the Three Disasters, Kozuki Oden, Golden Lion Shiki, new looks for Marco, Enel, Nami,
Hawk-Eye and other crewmates, and more than can be counted.<br>
2. New mounts: Shimanu, Komachiyo, Zeus and Prometheus.<br>
3. World bosses fixed; the events run every afternoon and evening.<br>
4. The map is fixed for the Christmas Eve edition: food and cannons every day.<br><br>
Known problems:<br>
1. Do not change anything before leaving the arena, or the arena may not appear.<br>
2. After opening a Devil Fruit, leave the game and come back.<br>
3. Do not go over 2.1 billion Berry.<br>
4. Training may not show the crewmate in training.<br>
5. Some events do not work.<br>
</blockquote></div>"""
