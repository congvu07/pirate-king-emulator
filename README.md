# Pirate King Emulator

A local game server, written in Python (asyncio), for the Flash client of **热血海贼王** (*Vua Hải Tặc*, "Pirate
King", BabelTime, V298). It replaces the CentOS virtual machine the repack shipped with: instead of running the
original `lcserver` + PHP (`rpcfw`) + MySQL stack, every RPC method is ported from the PHP source to Python.

> **Do not boot the original VM.** Its image is infected with Linux malware (see
> [docs/extraction.md](docs/extraction.md)). This project only reads files out of the disk image; it never runs
> anything from it.

## The game, in three parts

| Part | Original (in the VM) | Here |
|---|---|---|
| Game socket | `lcserver` (C++, port 8002) calling PHP `rpcfw` over FastCGI | `pirate-king-server run` (ports 8002 + 843) |
| Game data | MySQL 5.1 `pirate20002` + static tables in `rpcfw/data/btstore` | SQLite `data/pirate.db` (same tables, fresh start) + btstore read directly |
| Client + website | nginx serving `/home/pirate/www` (`T9NuoYa/` is the Flash client) | built-in web server (port 8080): launcher page + static client files |

## Running

The server reads the original game files from `work/rootfs/home/pirate` (see
[docs/extraction.md](docs/extraction.md)).

```powershell
uv sync
uv run python tools/copy_client.py     # once: copies the Flash client (1.5 GB of images, animations, sounds) to client/
uv run pirate-king-server run          # creates data/pirate.db on first start
uv run pirate-king-server db reset     # wipe all characters and start over
```

Then open `http://<this PC's IP>:8080/` (or `http://127.0.0.1:8080/`) in any browser and enter an account number
(11 or higher; each number is its own account, and the page remembers the last one). The account number is the
whole login: there is no ticket, so nothing expires, and `http://<this PC's IP>:8080/?sid=<number>` can be
bookmarked.

The game runs in Adobe's standalone **Flash Player projector** (`flashplayer_32_sa.exe`), since browsers no longer
run Flash. Run `launcher\install-play-button.bat` once (it registers a `pirateking:` link for your Windows user;
`uninstall-play-button.bat` removes it); then the page's **Play** button opens the game in the projector.
`launcher\pirate-king-launch.vbs` looks for the projector next to itself, then in `Old Games\launcher`, and opens
only the game's own address on this PC or the home network. Without the button, open the projector, choose
File → Open and paste the address the page shows. Allow ports 8080, 8002 and 843 in Windows Firewall if asked.

`?sid=<number>&embed=1` embeds the client in the page instead, for a browser with Flash or the Ruffle extension
(the game connection then goes over a WebSocket on `/ws`); Ruffle stops while unpacking the game data.

Settings come from `PK_*` environment variables: `PK_HOST` (default `0.0.0.0`), `PK_PORT` (`8002`),
`PK_POLICY_PORT` (`843`, `0` to disable), `PK_HTTP_PORT` (`8080`, `0` to disable), `PK_LOG_LEVEL` (`INFO`), `PK_GAME_ROOT`
(`work/rootfs/home/pirate`), `PK_DB` (`data/pirate.db`), `PK_CLIENT` (`client`; when missing, the client is served from
`work/.../www/T9NuoYa`).

## Tests

```powershell
uv run pytest
uv run ruff check src tests
uv run mypy
```

## Documentation

* [docs/progress.md](docs/progress.md): what works and what is left. **The** progress file.
* [docs/protocol.md](docs/protocol.md): the wire protocol (framing, AMF3, login flow).
* [docs/database.md](docs/database.md): the SQLite database, id generators and seeds.
* [docs/extraction.md](docs/extraction.md): how the server was pulled out of the VM image, and where everything is.
