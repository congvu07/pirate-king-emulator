"""Server-wide state shared by every connection."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .battle.data import BattleData
    from .content.btstore import Btstore
    from .content.wordfilter import WordFilter
    from .persistence import Database
    from .rpc.core import Session


@dataclass
class World:
    #: ``UserConf::MAX_ONLINE_USER``
    max_online: int = 1000
    sessions: set[Session] = field(default_factory=set)
    db: Database | None = None
    btstore: Btstore | None = None
    word_filter: WordFilter | None = None
    #: The battle server's skill, buffer and target tables.
    battle_data: BattleData | None = None
    #: The Flash client's files (its XML package holds some price lists); None when not there.
    client_root: Path | None = None
    #: Who stands in which town (the original ``lcserver`` kept this): ``{town_id: {uid: Presence}}``.
    towns: dict[int, dict[int, Any]] = field(default_factory=dict)

    @property
    def online(self) -> int:
        return len(self.sessions)

    def session_of(self, uid: int) -> Session | None:
        """The connection currently logged in as ``uid``, if any."""
        for session in self.sessions:
            if session.uid == uid:
                return session
        return None

    # Typed accessors for handlers: the server always sets these; a test world may leave them out.
    @property
    def store(self) -> Btstore:
        if self.btstore is None:
            raise RuntimeError("btstore not loaded")
        return self.btstore

    @property
    def database(self) -> Database:
        if self.db is None:
            raise RuntimeError("database not open")
        return self.db

    @property
    def battle(self) -> BattleData:
        if self.battle_data is None:
            raise RuntimeError("battle data not loaded")
        return self.battle_data

    def table(self, name: str) -> Any:
        return self.store[name]
