"""Teammate names in a question become id prefixes before any model sees it, so aliases stay on this machine."""

from __future__ import annotations

import re
import sqlite3
from difflib import SequenceMatcher

from rivals_atlas.analysis import stats
from rivals_atlas.core import queries
from rivals_atlas.core.filters import Filter

ID_CHARS = 8
MIN_WORD = 4
MIN_SIMILARITY = 0.8
WORD = re.compile(r"[\w.'-]+")


def _regulars(con: sqlite3.Connection) -> list[tuple[str, str]]:
    mates = stats.squad(con, Filter(mode=0), min_games=queries.REGULAR_GAMES)
    out = []
    for m in mates:
        alias = queries.player_alias(con, m["player_id"])
        if alias:
            out.append((alias.lower(), m["player_id"][:ID_CHARS]))
    return out


def _match(word: str, regulars: list[tuple[str, str]]) -> str | None:
    w = word.lower()
    if len(w) < MIN_WORD:
        return None
    for alias, pid in regulars:
        if alias == w or alias.startswith(w) or SequenceMatcher(None, w, alias).ratio() >= MIN_SIMILARITY:
            return pid
    return None


def resolve(con: sqlite3.Connection, question: str) -> str:
    """Replace each word that names a regular teammate with 'teammate <id prefix>'. Regulars are tried most games first."""
    regulars = _regulars(con)
    if not regulars:
        return question

    def swap(m: re.Match[str]) -> str:
        pid = _match(m.group(0), regulars)
        return f"teammate {pid}" if pid else m.group(0)

    return WORD.sub(swap, question)
