"""
Artilery — Gemini keys that visitors bring themselves.

A key lives only in this process's memory: never in the database, the event
queue or the logs. It is dropped after an hour without use, when the visitor
removes it, and whenever the server restarts.

This works because the hosted app runs the API and agents in one process. With
a separate worker (RUN_WORKERS=false) the agents could not see the keys, so the
option is switched off there.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Optional

IDLE_SECONDS = 3600
MAX_KEYS = 2000


@dataclass
class _Entry:
    key: str = field(repr=False)
    expires: float
    problem: Optional[str] = None


_entries: dict[str, _Entry] = {}
_lock = threading.Lock()


def _find(session: Optional[str]) -> Optional[_Entry]:
    entry = _entries.get(session or "")
    if entry and entry.expires < time.monotonic():
        del _entries[session or ""]
        return None
    return entry


def save(session: str, key: str) -> None:
    with _lock:
        now = time.monotonic()
        for old in [s for s, e in _entries.items() if e.expires < now]:
            del _entries[old]
        if len(_entries) >= MAX_KEYS:
            del _entries[min(_entries, key=lambda s: _entries[s].expires)]
        _entries[session] = _Entry(key, now + IDLE_SECONDS)


def use(session: Optional[str]) -> Optional[str]:
    """The visitor's key, if there is one. Using it keeps it for another hour."""
    with _lock:
        entry = _find(session)
        if entry is None:
            return None
        entry.expires = time.monotonic() + IDLE_SECONDS
        return entry.key


def remove(session: str) -> None:
    with _lock:
        _entries.pop(session, None)


def report(session: Optional[str], problem: Optional[str]) -> None:
    """Remember how the last call with this key went, to show the visitor."""
    with _lock:
        entry = _find(session)
        if entry:
            entry.problem = problem


def status(session: str) -> tuple[bool, Optional[str]]:
    """Whether the visitor's key is held, and what went wrong with it last."""
    with _lock:
        entry = _find(session)
        return entry is not None, entry.problem if entry else None
