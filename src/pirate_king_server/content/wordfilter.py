"""Sensitive-word filter (rpcfw's ``TrieFilter``, a PHP extension over ``rpcfw/data/trie_filter/dict_file``).

The dictionary is one word per line, UTF-8. Matching is case-sensitive substring search, like the extension
(the dictionary lists case variants itself).
"""

from __future__ import annotations

from pathlib import Path


class WordFilter:
    def __init__(self, words: list[str]) -> None:
        self.words = sorted({w for w in (w.strip() for w in words) if w}, key=len)

    @classmethod
    def load(cls, path: Path) -> WordFilter:
        return cls(path.read_text("utf-8", errors="replace").splitlines())

    def contains(self, text: str) -> bool:
        return any(word in text for word in self.words)

    def replace(self, text: str, mask: str = "*") -> str:
        """``TrieFilter::mb_replace``: every sensitive word becomes one ``mask`` per character. Scans left to
        right taking the longest word at each position, as a trie search does; matches do not overlap."""
        by_first = self._by_first()
        out: list[str] = []
        i = 0
        while i < len(text):
            for word in by_first.get(text[i], ()):
                if text.startswith(word, i):
                    out.append(mask * len(word))
                    i += len(word)
                    break
            else:
                out.append(text[i])
                i += 1
        return "".join(out)

    def _by_first(self) -> dict[str, list[str]]:
        """Words by their first character, longest first."""
        cached: dict[str, list[str]] | None = getattr(self, "_first", None)
        if cached is None:
            cached = {}
            for word in reversed(self.words):
                cached.setdefault(word[0], []).append(word)
            self._first = cached
        return cached
