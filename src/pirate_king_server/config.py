"""Settings, read from ``PK_*`` environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _int(name: str, default: int) -> int:
    value = os.environ.get(name)
    return int(value) if value else default


@dataclass(frozen=True, slots=True)
class Settings:
    #: Address the sockets bind to.
    host: str = "0.0.0.0"
    #: Game socket port (``flashvars.port``; 8002 in the original server).
    port: int = 8002
    #: Flash socket policy port; 0 disables it (the game port answers policy requests as well).
    policy_port: int = 843
    #: Web server for the launcher page and the client files; 0 disables it.
    http_port: int = 8080
    log_level: str = "INFO"
    #: ``/home/pirate`` of the original server, as extracted (see docs/extraction.md).
    game_root: Path = Path("work/rootfs/home/pirate")
    #: The Flash client's files, copied into the project by ``tools/copy_client.py``.
    client: Path = Path("client")
    #: The SQLite database; created on first start.
    database: Path = Path("data/pirate.db")
    #: Put the 2013 monster and hero stats back over the 2022 ``CREATURES`` (``content/legacy_stats``). Off: the
    #: 2022 values are used, as the user chose.
    legacy_stats: bool = False
    #: 🧪 Monsters' base hp from 2013 where the 2022 data raised it (Wapol: 50,005,770 -> 5,770), everything else
    #: 2022 (``legacy_stats.apply_monster_hp``; the user's request). ``PK_LEGACY_MONSTER_HP=0`` turns it off.
    legacy_monster_hp: bool = True

    @property
    def rpcfw(self) -> Path:
        return self.game_root / "rpcfw"

    @property
    def www(self) -> Path:
        return self.game_root / "www"

    @property
    def client_root(self) -> Path:
        """The project's copy of the client, else the extracted original (``www/T9NuoYa``)."""
        return self.client if self.client.is_dir() else self.www / "T9NuoYa"

    @classmethod
    def from_env(cls) -> Settings:
        default = cls()
        return cls(
            host=os.environ.get("PK_HOST", default.host),
            port=_int("PK_PORT", default.port),
            policy_port=_int("PK_POLICY_PORT", default.policy_port),
            http_port=_int("PK_HTTP_PORT", default.http_port),
            log_level=os.environ.get("PK_LOG_LEVEL", default.log_level).upper(),
            game_root=Path(os.environ.get("PK_GAME_ROOT", str(default.game_root))),
            client=Path(os.environ.get("PK_CLIENT", str(default.client))),
            database=Path(os.environ.get("PK_DB", str(default.database))),
            legacy_stats=os.environ.get("PK_LEGACY_STATS", "") == "1",
            legacy_monster_hp=os.environ.get("PK_LEGACY_MONSTER_HP", "1") != "0",
        )
