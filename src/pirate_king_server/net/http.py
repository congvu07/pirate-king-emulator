"""The web side: the launcher page and the Flash client's files (``www/T9NuoYa`` of the original server).

The original nginx site is not served as is. Its launcher pages point at the VM's address (192.168.0.142), carry
leftovers of a VBScript infection and an anti-devtools script, and the directory also holds a PHP web shell
(``T9NuoYa/php.php``). Instead this server:

* answers ``/`` with the website (``net/portal``: log in, register, member page, server list), whose server button
  leads to the Play page for the account;
* answers ``/T9NuoYa/T9NuoYa.html?sid=`` (the original launcher's address) with its own launcher page, whose
  ``flashvars`` point at this host;
* serves only static client files (``.swf``, images, sounds, data files) from ``T9NuoYa/``; never scripts or pages;
* answers ``/crossdomain.xml`` so Flash may load from any of this machine's addresses;
* bridges ``/ws`` (WebSocket) to the game port, for Ruffle (``net/websocket.py``).

Everything goes through this one address: open ``http://<this machine>:<http port>/``, log in, Play, pick the
server. The game runs in the page, in a browser with Flash Player (Coowon); other browsers hand it to Coowon.
Website accounts play through their own link (``/play/<key>``, see ``net/portal``): the client gets the
account's random link key as ``pid`` and the game login turns it back into the account id. With the website, a
plain number in ``?sid=`` (the original launcher's form) is not accepted; without it, it is the account.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import logging
import mimetypes
import re
import time
from dataclasses import dataclass
from email.utils import formatdate
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from ..content import monster_text
from . import swf_size, websocket, xml_package
from .portal import Portal

log = logging.getLogger(__name__)

CLIENT_DIR = "T9NuoYa"
#: The team fight viewer's half-size models (``HttpServer._small_model``).
SMALL_MODEL = "_small.swf"
#: Pictures drawn for this server (``tools/art/``) that the client names but lacks, served in their place:
#: ``assets/bitmaps/<path>`` from ``content/art/<path>``.
BITMAPS = Path("assets") / "bitmaps"
ART_ROOT = Path(__file__).resolve().parents[1] / "content" / "art"
#: File types the client loads. Everything else (``.php``, ``.html``, ``.fla``, backups...) is refused.
ALLOWED_SUFFIXES = {".swf", ".png", ".jpg", ".jpeg", ".gif", ".mp3", ".xml", ".cxml", ".txt", ".m", ".ico", ".css"}
ALLOWED_FILES = {"swfobject.js"}
CONTENT_TYPES = {
    ".swf": "application/x-shockwave-flash",
    ".xml": "text/xml; charset=utf-8",
    ".cxml": "application/octet-stream",
    ".txt": "text/plain; charset=utf-8",
    ".m": "application/octet-stream",
    ".mp3": "audio/mpeg",
    ".js": "application/javascript",
}
CROSSDOMAIN = (
    b'<?xml version="1.0"?>\n<cross-domain-policy>\n'
    b'  <allow-access-from domain="*" />\n</cross-domain-policy>\n'
)
MAX_HEADER = 16 * 1024
MAX_FORM = 8 * 1024
#: ``UserConf::PID_MAX_RETAIN``: accounts 1-10 belong to the arena NPCs.
PID_RESERVED = 10


@dataclass(frozen=True)
class LauncherConfig:
    """``flashvars`` of the original launcher (``T9NuoYa.html``)."""

    game_port: int
    #: Where the WebSocket bridge connects to the game port (this machine).
    game_host: str = "127.0.0.1"
    server_id: str = "game20002"
    open_date_time: str = "2015-10-18-00-00-00"
    merge_server_time: str = "2015-10-18-15-00-00"


def client_timezone_offset(now: float | None = None) -> int:
    """The ``offset`` flashvar: this server's timezone as Flash's ``Date.timezoneOffset`` (minutes, UTC − local).

    The client keeps its clock and its game days (04:00 resets: sign-in, daily counters) in that timezone; without
    the flashvar it assumes UTC+8 (``TimeManager.TIMEZONE_OFFSET_EAST_8``), so on a server elsewhere the client's
    day turned over hours before the server's and offered rewards the server then refused as already taken. The
    client reads 0 as "not given", so a server on UTC still gets UTC+8 on the client."""
    return -int(time.localtime(now).tm_gmtoff) // 60


class HttpServer:
    def __init__(self, client_root: Path, launcher: LauncherConfig, portal: Portal | None = None) -> None:
        """``client_root``: the client's files (``client/``, or ``www/T9NuoYa`` of the extracted server); served
        under ``/T9NuoYa/`` as the original did. Without ``portal``, ``/`` is the launcher page."""
        self.client_root = client_root.resolve()
        if not self.client_root.is_dir():
            raise FileNotFoundError(f"client files not found: {self.client_root}")
        self.launcher = launcher
        self.portal = portal

    def play_page(self, host_header: str, account: int, key: str) -> str:
        return self.launcher_page(host_header, key)

    def _resolve(self, sid: str) -> tuple[str, str] | None:
        """``?sid=``: (the account number shown, the ``pid`` the client sends), or None. A link key stands for its
        website account. With the website, nothing else is accepted (a plain number would be a save anyone could
        open); without it, any number above the reserved ones is an account, as in the original launcher."""
        if self.portal is not None:
            account = self.portal.accounts.by_key(sid)
            return (str(account), sid) if account is not None else None
        if not re.fullmatch(r"\d{1,10}", sid) or int(sid) <= PID_RESERVED:
            return None
        return sid, sid

    # -- connection handling -----------------------------------------------------------------------------------
    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                try:
                    head = await reader.readuntil(b"\r\n\r\n")
                except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
                    return
                if len(head) > MAX_HEADER:
                    return
                lines = head.decode("latin-1").split("\r\n")
                parts = lines[0].split()
                if len(parts) != 3:
                    await self._send(writer, 400, b"bad request", "text/plain", head_only=False, keep_alive=False)
                    return
                method, target, version = parts
                headers = {}
                for line in lines[1:]:
                    name, _, value = line.partition(":")
                    if name:
                        headers[name.strip().lower()] = value.strip()
                if method == "GET" and urlsplit(target).path == websocket.PATH and websocket.is_upgrade(headers):
                    writer.write(websocket.handshake(headers))
                    await writer.drain()
                    await websocket.bridge(reader, writer, self.launcher.game_host, self.launcher.game_port)
                    return
                keep_alive = version == "HTTP/1.1" and "close" not in headers.get("connection", "").lower()
                url = urlsplit(target)
                if self.portal is not None and self.portal.handles(unquote(url.path)) and method in ("GET", "HEAD",
                                                                                                   "POST"):
                    form: dict[str, list[str]] = {}
                    if method == "POST":
                        length = int(headers.get("content-length", "0") or 0)
                        if not 0 <= length <= MAX_FORM:
                            await self._send(writer, 400, b"bad request", "text/plain", False, keep_alive=False)
                            return
                        raw = await reader.readexactly(length)
                        form = parse_qs(raw.decode("utf-8", errors="replace"))
                    peer = writer.get_extra_info("peername")
                    # a name no request header can have (a header line starting with ":" is skipped above)
                    headers[":peer"] = str(peer[0]) if isinstance(peer, tuple) and peer else ""
                    page = self.portal.respond(method, unquote(url.path), parse_qs(url.query), form, headers)
                    await self._send(writer, page.status, page.body, page.ctype, method == "HEAD", keep_alive,
                                     page.headers)
                    if not keep_alive:
                        return
                    continue
                if method not in ("GET", "HEAD"):
                    await self._send(writer, 405, b"method not allowed", "text/plain", False, keep_alive=False)
                    return
                status, body, ctype = self.respond(target, headers.get("host", ""))
                if status >= 400:
                    log.info("http %s %s -> %d", method, target, status)
                await self._send(writer, status, body, ctype, method == "HEAD", keep_alive)
                if not keep_alive:
                    return
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    @staticmethod
    async def _send(
        writer: asyncio.StreamWriter, status: int, body: bytes, ctype: str, head_only: bool, keep_alive: bool,
        extra: list[tuple[str, str]] | None = None,
    ) -> None:
        reason = {200: "OK", 204: "No Content", 303: "See Other", 400: "Bad Request", 403: "Forbidden",
                  404: "Not Found", 405: "Method Not Allowed"}
        head = (
            f"HTTP/1.1 {status} {reason.get(status, 'Error')}\r\n"
            f"Date: {formatdate(usegmt=True)}\r\n"
            f"Content-Type: {ctype}\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Connection: {'keep-alive' if keep_alive else 'close'}\r\n"
            + "".join(f"{k}: {v}\r\n" for k, v in extra or [])
            + "Cache-Control: no-cache\r\n\r\n"
        )
        writer.write(head.encode("latin-1") + (b"" if head_only else body))
        await writer.drain()

    # -- routing -------------------------------------------------------------------------------------------------
    def respond(self, target: str, host_header: str) -> tuple[int, bytes, str]:
        url = urlsplit(target)
        path = unquote(url.path)
        if path in ("/", "/index.html", f"/{CLIENT_DIR}/{CLIENT_DIR}.html", f"/{CLIENT_DIR}/"):
            query = parse_qs(url.query)
            sid, embed = query.get("sid", [""])[0], query.get("embed", [""])[0] == "1"
            return 200, self.launcher_page(host_header, sid, embed).encode("utf-8"), "text/html; charset=utf-8"
        if path == "/favicon.ico":
            return 204, b"", "image/x-icon"
        if path == "/crossdomain.xml":
            return 200, CROSSDOMAIN, "text/xml"
        if path.startswith(f"/{CLIENT_DIR}/"):
            return self.static_file(path[len(CLIENT_DIR) + 2 :])
        return 404, b"not found", "text/plain"

    def static_file(self, relative: str) -> tuple[int, bytes, str]:
        if not relative or "\\" in relative or "\0" in relative:
            return 404, b"not found", "text/plain"
        file = (self.client_root / relative).resolve()
        if not file.is_relative_to(self.client_root):
            return 403, b"forbidden", "text/plain"
        suffix = file.suffix.lower()
        if suffix not in ALLOWED_SUFFIXES and file.name not in ALLOWED_FILES:
            return 403, b"forbidden", "text/plain"
        if not file.is_file():
            file = self._small_model(file) or self._drawn_art(file) or file
        if not file.is_file():
            return 404, b"not found", "text/plain"
        ctype = CONTENT_TYPES.get(suffix) or mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        if file == self.client_root / xml_package.PACKAGE:
            return 200, xml_package.served(file), ctype
        if file.parent == self.client_root / monster_text.FOLDER and file.name.endswith(monster_text.SUFFIX):
            return 200, monster_text.served(file), ctype
        if file == self.client_root / swf_size.FILE:
            return 200, swf_size.served(file), ctype
        return 200, file.read_bytes(), ctype

    def _drawn_art(self, file: Path) -> Path | None:
        """A picture drawn for this server in place of one the client lacks (``ART_ROOT``)."""
        if not file.is_relative_to(self.client_root / BITMAPS):
            return None
        drawn = ART_ROOT / file.relative_to(self.client_root / BITMAPS)
        return drawn if drawn.is_file() else None

    def _small_model(self, file: Path) -> Path | None:
        """The team fight viewer loads ``battle/<model>_small.swf`` (half-size animations), most of which are missing
        from this client: the copy in ``teamWar/`` if there is one, else the normal ``battle/<model>.swf``, whose
        animations the patched viewer (``SourceManagerOfTW.getRoleActionAnimation``) draws at half size."""
        if file.parent != self.client_root / "assets" / "battle" or not file.name.endswith(SMALL_MODEL):
            return None
        for candidate in (self.client_root / "assets" / "teamWar" / file.name,
                          file.with_name(file.name[: -len(SMALL_MODEL)] + ".swf")):
            if candidate.is_file():
                return candidate
        return None

    def launcher_page(self, host_header: str, sid: str, embed: bool = False) -> str:
        """The account form; with an account, the Play page (which leads to the game page), or with ``embed`` the
        game page itself, for a browser with Flash Player (Coowon)."""
        host = _hostname(host_header) or "127.0.0.1"
        authority = host_header if re.fullmatch(r"[A-Za-z0-9.\-]{1,253}(:\d{1,5})?", host_header) else host
        origin = f"http://{authority}/{CLIENT_DIR}/"
        resolved = self._resolve(sid)
        if resolved is None:
            return _USE_WEBSITE_PAGE if self.portal is not None else _LOGIN_PAGE
        account, pid = resolved
        c = self.launcher
        flashvars = {
            "host": host, "assetPath": origin + "assets/", "port": str(c.game_port), "AMF": "3",
            "serverID": c.server_id, "openDateTime": c.open_date_time, "mergeServerTime": c.merge_server_time,
            "swfURL": origin + "Main.swf", "configURL": origin + "loadingTips.xml", "pid": pid,
            "offset": str(client_timezone_offset()),
        }
        encoded = "&".join(f"{k}={quote(v, safe='')}" for k, v in flashvars.items())
        if not embed:
            page = f"{origin}{CLIENT_DIR}.html?sid={pid}&embed=1"
            return _PLAY_PAGE.format(sid=account, link=html.escape("pirateking:" + quote(page, safe="")),
                                     embed=html.escape(page), embed_js=_js(page))
        proxy_url = f"ws://{authority}{websocket.PATH}"
        return _GAME_PAGE.format(origin=html.escape(origin), flashvars=html.escape(encoded), proxy_host=_js(host),
                                 proxy_port=c.game_port, proxy_url=_js(proxy_url))


def _hostname(host_header: str) -> str:
    """``Host`` header without the port; only plain host names and IPv4 addresses are accepted."""
    host = host_header.rsplit(":", 1)[0] if host_header.count(":") == 1 else host_header
    return host if re.fullmatch(r"[A-Za-z0-9.\-]{1,253}", host) else ""


def _js(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("<", "\\x3c") + '"'


_LOGIN_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Pirate King</title>
<style>body{background:#000;color:#ddd;font-family:sans-serif;text-align:center;padding-top:15%}
input,button{font-size:1.2em;padding:.3em}</style></head>
<body><h1>Pirate King</h1>
<form method="get" action="/" onsubmit="localStorage.setItem('pk.sid', this.sid.value)">
<p>Account number (any number from 11 up; each number is a separate account):</p>
<input name="sid" type="number" min="11" max="4294967295" required autofocus > <button>Play</button></form>
<script>var last = localStorage.getItem("pk.sid"); if (last) document.forms[0].sid.value = last;</script>
</body></html>
"""

_USE_WEBSITE_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Pirate King</title>
<style>body{background:#000;color:#ddd;font-family:sans-serif;text-align:center;padding-top:15%}
a{color:#fc0}</style></head>
<body><h1>Pirate King</h1>
<p>This game address is not valid (any more). Every player has their own game link:</p>
<p><a href="/">log in on the website</a> (or register) and use the link on your member page.</p>
</body></html>
"""

#: A browser with its own Flash Player (Coowon) goes straight on to the game page. Any other browser cannot run the
#: game: the button opens the game page in Coowon through a ``pirateking:`` link (``launcher/``). The Ruffle
#: extension also announces a Flash plugin (file name ``ruffle.js``), but cannot run this client.
_PLAY_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Pirate King</title>
<script>
var m = navigator.mimeTypes && navigator.mimeTypes["application/x-shockwave-flash"], p = m && m.enabledPlugin;
if (p && !/ruffle/i.test(p.filename + p.name)) {{ location.replace({embed_js}); }}
</script>
<style>body{{background:#000;color:#ddd;font-family:sans-serif;text-align:center;padding-top:10%}}
a.play{{display:inline-block;font-size:1.6em;padding:.5em 2em;background:#c80;color:#fff;border-radius:.3em;
text-decoration:none}} input{{width:60%;font-size:.9em;padding:.3em}} small{{color:#999}}</style></head>
<body><h1>Pirate King</h1>
<p>Account {sid}</p>
<p>This browser has no Flash, so the game opens in the Coowon browser.</p>
<p><a class="play" href="{link}">Open the game</a></p>
<p><small>If nothing opens, run <code>launcher\\install-play-button.bat</code> once, or open this address in
Coowon:</small></p>
<p><input readonly value="{embed}" onclick="this.select()"></p>
<p><small><a href="/" style="color:#999">Back to the website</a></small></p>
</body></html>
"""


#: Ruffle (extension or self-hosted) reads ``window.RufflePlayer.config``: the game socket goes through the
#: WebSocket bridge. Real Flash Player ignores it and connects to the game port itself. Unpacking the 431 XML tables
#: is one long script; Ruffle stops scripts after 15 s by default, so the limit is raised to 5 minutes.
_GAME_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Pirate King</title>
<style>html,body{{height:100%;margin:0;background:#000;overflow:hidden}}
#game{{text-align:center}} #loading{{display:inline-block;vertical-align:top}}</style>
<script>
  // The game keeps the original page's 1260 x 660 shape and fills the window (the client scales with its stage).
  // The client calls doResize itself once it runs.
  function doResize() {{
    var game = document.getElementById("loading"), w = window.innerWidth, h = window.innerHeight;
    var k = Math.min(w / 1260, h / 660);
    if (!game || !(k > 0)) return;
    game.width = Math.floor(1260 * k); game.height = Math.floor(660 * k);
    document.getElementById("game").style.paddingTop = Math.floor((h - 660 * k) / 2) + "px";
  }}
  window.onresize = doResize;
  window.RufflePlayer = window.RufflePlayer || {{}};
  window.RufflePlayer.config = Object.assign(window.RufflePlayer.config || {{}}, {{
    socketProxy: [{{host: {proxy_host}, port: {proxy_port}, proxyUrl: {proxy_url}}}],
    autoplay: "on", unmuteOverlay: "hidden", letterbox: "on", warnOnUnsupportedContent: false,
    maxExecutionDuration: 300,
    allowScriptAccess: true, base: "{origin}"
  }});
</script></head>
<body><div id="game">
<embed id="loading" name="loading" src="{origin}loading.swf" type="application/x-shockwave-flash" width="1260"
  height="660" quality="high" bgcolor="#000000" allowscriptaccess="always" allowfullscreen="true"
  base="{origin}" flashvars="{flashvars}">
</div><script>doResize();</script></body>
</html>
"""


async def start_http(host: str, port: int, server: HttpServer) -> asyncio.Server:
    srv = await asyncio.start_server(server.handle, host, port, limit=MAX_HEADER * 2)
    log.info("web server on http://%s:%d/ (client files from %s)", host, port, server.client_root)
    return srv
