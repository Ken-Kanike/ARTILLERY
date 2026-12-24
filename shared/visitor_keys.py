"""
Artilery — AI keys that visitors bring themselves.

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

from shared.providers import Connection

IDLE_SECONDS = 3600
MAX_KEYS = 2000


@dataclass
class Entry:
    connection: Connection
    models: list[str] = field(repr=False)
    expires: float = 0
    model: Optional[str] = None  # nothing is sent to the provider until one is chosen
    problem: Optional[str] = None


_entries: dict[str, Entry] = {}
_lock = threading.Lock()


def _find(session: Optional[str]) -> Optional[Entry]:
    entry = _entries.get(session or "")
    if entry and entry.expires < time.monotonic():
        del _entries[session or ""]
        return None
    return entry


def save(session: str, connection: Connection, models: list[str]) -> None:
    with _lock:
        now = time.monotonic()
        for old in [s for s, e in _entries.items() if e.expires < now]:
            del _entries[old]
        if session not in _entries and len(_entries) >= MAX_KEYS:
            del _entries[min(_entries, key=lambda s: _entries[s].expires)]
        _entries[session] = Entry(connection, models, now + IDLE_SECONDS)


def get(session: Optional[str]) -> Optional[Entry]:
    """What this visitor connected, if anything."""
    with _lock:
        return _find(session)


def use(session: Optional[str]) -> Optional[tuple[Connection, str]]:
    """The visitor's connection and model, once both are set. Using it keeps it for another hour."""
    with _lock:
        entry = _find(session)
        if entry is None or entry.model is None:
            return None
        entry.expires = time.monotonic() + IDLE_SECONDS
        return entry.connection, entry.model


def choose(session: str, connection: Connection, model: str) -> bool:
    """Set the model, unless the visitor changed or removed the key in the meantime."""
    with _lock:
        entry = _find(session)
        if entry is None or entry.connection is not connection:
            return False
        entry.model, entry.problem = model, None
        entry.expires = time.monotonic() + IDLE_SECONDS
        return True


def remove(session: str) -> None:
    with _lock:
        _entries.pop(session, None)


def report(session: Optional[str], problem: Optional[str]) -> None:
    """Remember how the last call with this key went, to show the visitor."""
    with _lock:
        entry = _find(session)
        if entry:
            entry.problem = problem
