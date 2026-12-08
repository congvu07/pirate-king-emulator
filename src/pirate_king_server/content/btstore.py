"""Static game data: the btstore tables of ``rpcfw/data/btstore`` (rpcfw's ``btstore_get()``).

Each file is one table (``ARMY``, ``ITEMS``...) in PHP ``serialize()`` format; a directory is a group of tables.
Tables are loaded lazily on first access and kept in memory.

    store = Btstore(path)
    store["ARMY"][101]["name"]

Parsing the big tables takes seconds (``CREATURES`` alone is tens of MB), so with a ``cache_dir`` each parsed
table is also saved as a pickle and reused while the source file is unchanged. The cache only ever holds files
this class wrote itself.
"""

from __future__ import annotations

import logging
import pickle
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from .phpserialize import PhpObject, loads

log = logging.getLogger(__name__)

_CACHE_VERSION = 1


class Btstore:
    def __init__(self, root: Path, cache_dir: Path | None = None,
                 patches: Mapping[str, Callable[[Any], None]] | None = None) -> None:
        """``patches``: table name -> a function that corrects the table in place once it is loaded (see
        ``legacy_stats``)."""
        if not root.is_dir():
            raise FileNotFoundError(f"btstore directory not found: {root}")
        self.root = root
        self.cache_dir = cache_dir
        self.patches = dict(patches or {})
        self._cache: dict[str, Any] = {}

    def __getitem__(self, name: str) -> Any:
        value = self._cache.get(name)
        if value is None:
            path = self.root / name
            if path.is_dir():
                value = Btstore(path, self.cache_dir / name if self.cache_dir else None)
            elif path.is_file():
                value = self._load(path)
                if name in self.patches:
                    self.patches[name](value)
            else:
                raise KeyError(name)
            self._cache[name] = value
        return value

    def _load(self, path: Path) -> Any:
        stat = path.stat()
        key = (_CACHE_VERSION, stat.st_size, stat.st_mtime_ns)
        cached = self.cache_dir / f"{path.name}.pickle" if self.cache_dir else None
        if cached is not None and cached.is_file():
            try:
                with cached.open("rb") as f:
                    stored_key, value = pickle.load(f)
                if stored_key == key:
                    return value
            except (OSError, pickle.UnpicklingError, EOFError, ValueError, AttributeError):
                log.warning("ignoring unreadable btstore cache %s", cached)
        value = loads(path.read_bytes())
        if cached is not None:
            cached.parent.mkdir(parents=True, exist_ok=True)
            tmp = cached.with_suffix(".tmp")
            with tmp.open("wb") as f:
                pickle.dump((key, value), f, protocol=pickle.HIGHEST_PROTOCOL)
            tmp.replace(cached)
        return value

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and (self.root / name).exists()

    def names(self) -> list[str]:
        return sorted(p.name for p in self.root.iterdir() if not p.name.startswith("."))


__all__ = ["Btstore", "PhpObject"]
