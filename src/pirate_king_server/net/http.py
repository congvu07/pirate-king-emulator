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

Everything goes through this one address: open ``http://<this machine>:<http port>/``, log in, Start game, pick the
server. Website accounts play through their own link (``/play/<key>``, see ``net/portal``): the client gets the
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
from dataclasses import dataclass
from email.utils import formatdate
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import swf_size, websocket, xml_package
from .portal import Portal

log = logging.getLogger(__name__)

CLIENT_DIR = "T9NuoYa"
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
            return 404, b"not found", "text/plain"
        ctype = CONTENT_TYPES.get(suffix) or mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        if file == self.client_root / xml_package.PACKAGE:
            return 200, xml_package.served(file), ctype
        if file == self.client_root / swf_size.FILE:
            return 200, swf_size.served(file), ctype
        return 200, file.read_bytes(), ctype

    def launcher_page(self, host_header: str, sid: str, embed: bool = False) -> str:
        """The account form; with an account, the Play page for the Flash Player projector, or with ``embed`` the
        page that embeds the client (a browser with Flash Player or Ruffle)."""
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
        }
        encoded = "&".join(f"{k}={quote(v, safe='')}" for k, v in flashvars.items())
        if not embed:
            swf = f"{origin}loading.swf?{encoded}"
            link = "pirateking:" + quote(swf, safe="")
            return _PLAY_PAGE.format(sid=account, swf=html.escape(swf), link=html.escape(link),
                                     embed=html.escape(f"/{CLIENT_DIR}/{CLIENT_DIR}.html?sid={pid}&embed=1"))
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

#: The page for the Flash Player projector (no browser runs Flash any more): a Play button that opens a
#: ``pirateking:`` link (``launcher/install-play-button.bat`` registers it), and the address to open by hand.
_PLAY_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Pirate King</title>
<style>body{{background:#000;color:#ddd;font-family:sans-serif;text-align:center;padding-top:10%}}
a.play{{display:inline-block;font-size:1.6em;padding:.5em 2em;background:#c80;color:#fff;border-radius:.3em;
text-decoration:none}} input{{width:80%;font-size:.9em;padding:.3em}} small{{color:#999}}</style></head>
<body><h1>Pirate King</h1>
<p>Account {sid}</p>
<p><a class="play" href="{link}">Play</a></p>
<p><small>The button opens the Flash Player projector (run <code>launcher\\install-play-button.bat</code> once).
Without it, start <code>flashplayer_32_sa.exe</code>, choose File &rarr; Open and paste this address:</small></p>
<p><input readonly value="{swf}" onclick="this.select()"></p>
<p><small><a href="/" style="color:#999">Back to the website</a> &middot;
<a href="{embed}" style="color:#999">play in this page</a> (a browser with Flash or Ruffle)</small></p>
</body></html>
"""


#: Ruffle (extension or self-hosted) reads ``window.RufflePlayer.config``: the game socket goes through the
#: WebSocket bridge. Real Flash Player ignores it and connects to the game port itself. Unpacking the 431 XML tables
#: is one long script; Ruffle stops scripts after 15 s by default, so the limit is raised to 5 minutes.
_GAME_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Pirate King</title>
<style>html,body{{height:100%;margin:0;background:#000;overflow:hidden}}
#game{{display:flex;justify-content:center}}</style>
<script>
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
</div></body>
</html>
"""


async def start_http(host: str, port: int, server: HttpServer) -> asyncio.Server:
    srv = await asyncio.start_server(server.handle, host, port, limit=MAX_HEADER * 2)
    log.info("web server on http://%s:%d/ (client files from %s)", host, port, server.client_root)
    return srv
